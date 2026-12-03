import json
import hashlib
import os
import time
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from pydantic import ValidationError

from encore_agent.agents.literature_agent import (
    ActionSelectionError,
    choose_structured_decision,
)

from encore_agent.harness.contracts import (CrossrefArguments, CrossrefRecord, InvestigationResult, PDFEvidence,
                                           PaperIdentity, PaperIdentitySubmission,
                                           TitleSearchResult, ToolAction)
from encore_agent.harness.logging import EventLog, utc_now
from encore_agent.harness.permissions import ProjectAccess
from encore_agent.memory.storage import Storage
from encore_agent.monitoring.scanner import reconcile_pdfs, scan_project
from encore_agent.tools.crossref import CrossrefError, CrossrefTool
from encore_agent.tools.doi_ranking import rank_doi_candidates
from encore_agent.tools.doi_verification import verify_doi_evidence
from encore_agent.tools.openalex import OpenAlexTool
from encore_agent.tools.library_mcp import call_tool as call_library_tool, discover_tools
from encore_agent.tools.paper_metadata import find_doi_candidates
from encore_agent.tools.paper_index import _ris_fields, _verification_note, _verified_paper, _write_paper_index
from encore_agent.tools.pdf_reader import PdfReaderTool, extract_explicit_doi
from encore_agent.tools.project_files import ProjectFiles

def _discovered_dois(history: list[dict], inventory: list[dict] = ()) -> dict:
    """Return candidates from observed tool results with their actual source."""
    found = {}
    for index, step in enumerate(history):
        action = step.get("action")
        observation = step.get("observation") or {}
        source = {"action": action, "history_index": index}
        values = []
        if action == "analyze_pdf" and index == 0:
            values = [(item.get("doi"), item.get("page_number"))
                      for item in inventory]
        elif action == "extract_explicit_doi":
            for candidate in observation.get("candidates", []):
                for occurrence in candidate.get("occurrences", []):
                    values.append((candidate.get("doi"), occurrence.get("page_number")))
        elif action == "search_doi_by_metadata":
            values = [(hit.get("doi"), None) for hit in observation.get("hits", [])]
        elif action == "library_mcp" and observation.get("ok"):
            source.update({"server": step.get("arguments", {}).get("server"),
                           "tool": step.get("arguments", {}).get("tool")})
            text = observation.get("text", "")
            if isinstance(text, str):
                try:
                    content = json.loads(text)
                except ValueError:
                    content = text
                pending = [content]
                while pending:
                    value = pending.pop()
                    if isinstance(value, dict):
                        pending.extend(value.values())
                    elif isinstance(value, list):
                        pending.extend(value)
                    elif isinstance(value, str):
                        # The page argument is required by the existing text parser;
                        # external results do not acquire a PDF page reference.
                        values.extend((item["doi"], None) for item in find_doi_candidates(1, value))
        for value, page in values:
            try:
                doi = CrossrefArguments.model_validate({"doi": value}).doi
            except ValidationError:
                continue
            reference = {**source, "page_number": page}
            found.setdefault(doi, [])
            if reference not in found[doi]:
                found[doi].append(reference)
    return found


def get_allowed_tool_actions(state: dict) -> dict:
    """Step 5 policy for structured tools; the existing LLM policy is unchanged."""
    if not isinstance(state, dict) or not isinstance(state.get("history", []), list):
        raise ValueError("Invalid structured-tool state")
    history = state.get("history", [])
    if len(history) >= 8:
        return {"finish": {}}
    evidence = state.get("pdf_evidence")
    if evidence is None:
        return {"analyze_pdf": {"page_numbers": [1]}}
    pdf = PDFEvidence.model_validate(evidence)
    # Recompute from source occurrences; a cached ranking must not authorize a DOI.
    ranked = rank_doi_candidates(pdf)
    actions = {"finish": {}}
    identity = PaperIdentity.model_validate(state.get("paper_identity") or {})
    if any(item["status"] in ("verified", "verified_external") for item in state.get("verifications", [])):
        return actions
    if state.get("mcp_tools"):
        actions["library_mcp"] = {
            server: [{"name": tool["name"], "parameters": {
                name: {**{key: spec[key] for key in ("type", "enum", "anyOf", "minimum", "maximum")
                          if key in spec},
                       "required": name in tool["schema"].get("required", [])}
                for name, spec in tool["schema"].get("properties", {}).items() if isinstance(spec, dict)}}
                for tool in tools]
            for server, tools in state["mcp_tools"].items()}
    last_analysis = max((i for i, item in enumerate(history) if item.get("action") == "analyze_pdf"), default=-1)
    if not any(item.get("action") == "extract_explicit_doi" for item in history[last_analysis + 1:]):
        actions["extract_explicit_doi"] = {}
    if identity.title and not any(item.get("action") in ("search_doi_by_metadata", "search_crossref_by_title")
                                  for item in history):
        actions["search_doi_by_metadata"] = {"title": identity.title, "limit": {"min": 1, "max": 5}}
    analyzed = {page.page_number for page in pdf.pages}
    if len(analyzed) < min(pdf.page_count, 3):
        actions["analyze_pdf"] = {"page_numbers": {"min": 1, "max": pdf.page_count,
                                                    "exclude": sorted(analyzed),
                                                    "remaining": min(pdf.page_count, 3) - len(analyzed)}}
    inspections = sum(item.get("action") == "inspect_pdf_evidence" for item in history)
    fully_inspected = {item.get("arguments", {}).get("page_number") for item in history
                       if item.get("action") == "inspect_pdf_evidence"
                       and not item.get("arguments", {}).get("region")
                       and not item.get("arguments", {}).get("block_id")}
    inspect_pages = [page.page_number for page in pdf.pages
                     if page.page_number not in fully_inspected]
    if inspections < 4 and inspect_pages:
        actions["inspect_pdf_evidence"] = {"page_numbers": inspect_pages}
    looked_up = {item.get("arguments", {}).get("doi", "").casefold() for item in history
                 if item.get("action") == "crossref_lookup"}
    attempts = state.get("attempts", {})
    if len(looked_up) < 2:
        arguments = [{"doi": row.doi, "page_number": page_number}
                     for row in ranked[:10] if row.doi not in looked_up
                     and sum(count for key, count in attempts.items()
                             if key.startswith(f"crossref_lookup:{row.doi}:")) < 2
                     for page_number in sorted({item.page_number or 1
                                                for item in row.occurrences})]
        arguments = arguments[:10]  # Leave room for independently discovered candidates.
        for doi, sources in _discovered_dois(history, state.get("doi_inventory", [])).items():
            if doi in looked_up or sum(count for key, count in attempts.items()
                                       if key.startswith(f"crossref_lookup:{doi}:")) >= 2:
                continue
            for source in sources:
                candidate = {"doi": doi}
                if source["page_number"] is not None:
                    candidate["page_number"] = source["page_number"]
                if candidate not in arguments:
                    arguments.append(candidate)
        if arguments:
            actions["crossref_lookup"] = arguments[:20]
    return actions


def execute_literature_tool(root: str, pdf_path: str, state: dict, proposal: dict,
                            *, crossref_tool: CrossrefTool | None = None) -> dict:
    """Validate and execute one structured tool action without changing model choice.

    The PDF path comes from the trusted caller, never action arguments. Outputs
    are checked before entering state. No tool here writes researcher files.
    """
    access = ProjectAccess(root)
    if not isinstance(pdf_path, str) or not pdf_path.lower().endswith(".pdf"):
        raise ValueError("Expected a project-relative PDF path")
    source = access.path(pdf_path)
    if not source.is_file() or source.stat().st_nlink > 1:
        raise ValueError("Expected a regular, non-hard-linked PDF")
    try:
        action = ToolAction.model_validate(proposal).root
        allowed = get_allowed_tool_actions(state)
    except ValidationError as exc:
        raise ValueError("Invalid structured tool action or state") from exc
    if action.action not in allowed:
        raise ValueError("Action is not allowed in the current state")
    arguments = action.arguments.model_dump(exclude_none=True)
    Storage(access).initialize()
    log = EventLog(access)
    reader = PdfReaderTool(ProjectFiles(access, log))
    observation = None
    next_state = {**state, "history": list(state.get("history", []))}
    if action.action == "analyze_pdf":
        pages = arguments["page_numbers"]
        prior = PDFEvidence.model_validate(state["pdf_evidence"]) if state.get("pdf_evidence") else None
        if prior is None:
            if pages != [1]:
                raise ValueError("Initial analysis must include page 1 only")
            data = reader.read_pdf_evidence(pdf_path, (1,), scan_all_dois=True)
            if not isinstance(data.get("doi_inventory"), list):
                raise ValueError("Invalid full-PDF DOI inventory")
            inventory = data.pop("doi_inventory")
            pdf = PDFEvidence.model_validate(data)
            next_state["doi_inventory"] = inventory
        else:
            already_read = {page.page_number for page in prior.pages}
            if (len(already_read) + len(pages) > 3
                    or any(page > prior.page_count or page in already_read for page in pages)):
                raise ValueError("Page is outside the allowed analysis budget")
            new = PDFEvidence.model_validate(reader.read_pdf_evidence(
                pdf_path, tuple(sorted(pages)), require_first_page=False))
            combined = prior.model_dump()
            combined["pages"].extend(page.model_dump() for page in new.pages)
            combined["blocks"].extend(block.model_dump() for block in new.blocks)
            combined["doi_occurrences"].extend(item.model_dump() for item in new.doi_occurrences
                                               if item.page_number is not None)
            pdf = PDFEvidence.model_validate(combined)
        ranking = rank_doi_candidates(pdf)
        next_state["pdf_evidence"] = pdf.model_dump()
        next_state["ranked_dois"] = [row.model_dump() for row in ranking]
        observation = {"pdf_evidence": pdf.model_dump(),
                       "ranked_dois": [row.model_dump() for row in ranking]}
    elif action.action == "inspect_pdf_evidence":
        pdf = PDFEvidence.model_validate(state["pdf_evidence"])
        page_number = arguments["page_number"]
        if page_number not in allowed["inspect_pdf_evidence"]["page_numbers"]:
            raise ValueError("Page is outside the allowed inspection budget")
        page = next((item for item in pdf.pages if item.page_number == page_number), None)
        if page is None:
            raise ValueError("Requested page is not in structured evidence")
        region = arguments.get("region")
        if region and (region[0] < 0 or region[1] < 0 or region[2] > page.width
                       or region[3] > page.height):
            raise ValueError("Region exceeds the PDF page bounds")
        block_id = arguments.get("block_id")
        blocks = [block for block in pdf.blocks if block.page_number == page_number
                  and (block_id is None or block.id == block_id)
                  and (region is None or not (block.bbox[2] < region[0] or block.bbox[0] > region[2]
                                              or block.bbox[3] < region[1] or block.bbox[1] > region[3]))]
        if block_id and not blocks:
            raise ValueError("Block ID is not in the selected page")
        observation = {"page_number": page_number, "blocks": [item.model_dump() for item in blocks],
                       "doi_occurrences": [item.model_dump() for item in pdf.doi_occurrences
                                           if item.page_number == page_number
                                           and (block_id is None or item.block_id == block_id)
                                           and (region is None or item.bbox is None or not (
                                               item.bbox[2] < region[0] or item.bbox[0] > region[2]
                                               or item.bbox[3] < region[1] or item.bbox[1] > region[3]))]}
    elif action.action == "crossref_lookup":
        doi = arguments["doi"]
        if arguments not in allowed["crossref_lookup"]:
            raise ValueError("DOI and page are not supported by PDF evidence")
        record = CrossrefRecord.model_validate((crossref_tool or CrossrefTool(log)).lookup(doi))
        if record.doi != doi:
            raise ValueError("Crossref returned a different DOI")
        sources = _discovered_dois(state.get("history", []), state.get("doi_inventory", [])).get(doi, [])
        observation = {"record": record.model_dump(),
                       "evidence_page": arguments.get("page_number"),
                       "candidate_sources": sources}
    elif action.action == "extract_explicit_doi":
        candidates = extract_explicit_doi(state["pdf_evidence"])
        pdf_data = PDFEvidence.model_validate(state["pdf_evidence"]).model_dump()
        pdf_data["doi_occurrences"] = [item for candidate in candidates for item in candidate["occurrences"]]
        pdf = PDFEvidence.model_validate(pdf_data)
        next_state["pdf_evidence"] = pdf.model_dump()
        next_state["ranked_dois"] = [row.model_dump() for row in rank_doi_candidates(pdf)]
        observation = {"candidates": candidates}
    elif action.action == "search_doi_by_metadata":
        if arguments["title"] != allowed[action.action]["title"]:
            raise ValueError("Title must match the extracted paper identity")
        search = TitleSearchResult.model_validate(
            (crossref_tool or CrossrefTool(log)).search_by_title(arguments["title"], limit=arguments["limit"]))
        if search.query != arguments["title"] or len(search.hits) > arguments["limit"]:
            raise ValueError("Crossref search returned an invalid query or too many hits")
        observation = search.model_dump()
    elif action.action == "library_mcp":
        observation = call_library_tool(state.get("mcp_tools", {}), arguments["server"],
                                        arguments["tool"], arguments["arguments"])
        if observation.get("error") in ("server_unavailable", "server_not_configured"):
            next_state["mcp_tools"] = {key: value for key, value in state["mcp_tools"].items()
                                       if key != arguments["server"]}
        log.record("library_mcp_call", server=arguments["server"], tool=arguments["tool"],
                   status="ok" if observation["ok"] else observation["error"])
    elif action.action == "finish":
        observation = InvestigationResult(
            source_pdf=pdf_path,
            status="unresolved",
            completion_reason=action.reason or "Investigation stopped",
        ).model_dump()
    next_state["history"].append({"action": action.action, "arguments": arguments,
                                  "observation": observation})
    log.record("structured_literature_tool", path=pdf_path, action=action.action)
    return {"state": next_state, "observation": observation,
            "status": "incomplete" if action.action == "finish" else "observed"}


def _structured_decision_context(state: dict, *, max_steps: int = 8) -> dict:
    """Keep the model input bounded while retaining IDs needed for citations."""
    policy = get_allowed_tool_actions(state)
    pdf = PDFEvidence.model_validate(state["pdf_evidence"]) if state.get("pdf_evidence") else None
    recent = []
    for item in state.get("history", [])[-5:]:
        summary = {"action": item["action"], "arguments": item.get("arguments", {})}
        observation = item.get("observation") or {}
        if item["action"] == "crossref_lookup":
            record = observation["record"]
            metadata = record["metadata"]
            summary["record"] = {"doi": record["doi"],
                "title": metadata.get("title"), "authors": metadata.get("author", [])[:10],
                "published": metadata.get("published"), "journal": metadata.get("container-title")}
            summary["verification"] = observation.get("verification")
            summary["candidate_sources"] = observation.get("candidate_sources", [])
        elif item["action"] == "inspect_pdf_evidence":
            summary["blocks"] = [{"id": block["id"], "text": block["text"][:350]}
                                  for block in sorted(observation.get("blocks", []),
                                                      key=lambda block: block["font"]["size_points_estimate"],
                                                      reverse=True)[:15]]
        elif item["action"] in ("search_crossref_by_title", "search_doi_by_metadata"):
            summary["hits"] = observation.get("hits", [])
        elif item["action"] == "extract_explicit_doi":
            summary["candidates"] = [{"doi": candidate["doi"],
                                       "pages": sorted({entry["page_number"] for entry in candidate["occurrences"]
                                                        if entry["page_number"] is not None})}
                                      for candidate in observation.get("candidates", [])[:10]]
        elif item["action"] == "library_mcp":
            summary["observation"] = {**observation}
            if isinstance(observation.get("text"), str):
                summary["observation"]["text"] = observation["text"][:1200]
                summary["observation"]["context_truncated"] = len(observation["text"]) > 1200
        elif item["action"] == "paper_identity":
            summary["observation"] = observation
        recent.append(summary)
    verified = any(item["status"] in ("verified", "verified_external") for item in state.get("verifications", []))
    submissions = ["tool"]
    history = state.get("history", [])
    identity_step = next((index for index in range(len(history) - 1, -1, -1)
                          if history[index]["action"] == "paper_identity"), None)
    if pdf and not verified and (identity_step is None or any(
            item["action"] == "analyze_pdf"
            for item in history[identity_step + 1:])):
        submissions.append("paper_identity")
    if verified:
        policy = {"finish": {}}
    context = {"allowed_actions": policy,
               "allowed_submissions": submissions,
               "remaining_decisions": max(0, max_steps - len(history)),
               "remaining_pdf_pages": (min(pdf.page_count, 3) - len(pdf.pages)
                                       if pdf and "analyze_pdf" in policy else 0 if pdf else 3),
               "paper_identity": state.get("paper_identity"),
               "verifications": state.get("verifications", []),
               "ranked_dois": [{"doi": row["doi"], "rank": row["rank"],
                                "factors": row["factors"], "warnings": row["warnings"]}
                               for row in state.get("ranked_dois", [])[:10]],
               "recent_history": recent,
               "output_contracts": {
                   "tool": "ToolAction: action, arguments, optional reason and missing_fields",
                   "paper_identity": "PaperIdentitySubmission: title|null, authors|null, required title_evidence_ids and optional author_evidence_ids lists of existing PDF block IDs"}}
    inventory = {}
    for item in state.get("doi_inventory", []):
        doi = item["doi"]
        inventory.setdefault(doi, [])
        if len(inventory[doi]) < 3:
            inventory[doi].append({"page": item["page_number"], "block_id": item["block_id"],
                                   "source": item["source"], "context": item["surrounding_text"][:80],
                                   "reference": item["context_indicators"]["reference_heading_before"]
                                   or item["context_indicators"]["citation_like_block"]})
    context["doi_inventory"] = [{"doi": doi, "occurrences": occurrences}
                                for doi, occurrences in list(inventory.items())[:30]]
    context["doi_inventory_truncated"] = len(inventory) > 30
    if pdf:
        context["pdf_page_count"] = pdf.page_count
        context["analyzed_pages"] = sorted(page.page_number for page in pdf.pages)
        prominent_ids = {block.id for block in sorted(
            (block for block in pdf.blocks if block.page_number == 1),
            key=lambda block: block.font.size_points_estimate, reverse=True)[:20]}
        visible_ids = {block.id for block in pdf.blocks[:15]} | prominent_ids
        context["pdf_blocks"] = [{"id": block.id, "page_number": block.page_number,
                                  "text": block.text[:250]}
                                 for block in pdf.blocks if block.id in visible_ids]
        context["pdf_info"] = {key: value[:300] for key, value in pdf.pdf_info.items()
                               if key.lower() in ("/title", "/author", "/subject")}
    return context


def _resolve_paper_identity(data: dict, pdf: PDFEvidence) -> PaperIdentity:
    """Resolve model-selected IDs to provenance from the extracted PDF, never the model."""
    selected = PaperIdentitySubmission.model_validate(data)
    blocks = {block.id: block for block in pdf.blocks}
    ids = (selected.title_evidence_ids + selected.author_evidence_ids
           + selected.publication_year_evidence_ids + selected.journal_evidence_ids)
    if any(block_id not in blocks for block_id in ids):
        raise ValueError("Identity evidence ID is not in the extracted PDF blocks")
    def references(block_ids):
        return [{"source": "page_text", "page_number": blocks[block_id].page_number,
                 "block_id": block_id} for block_id in block_ids]
    return PaperIdentity.model_validate({
        "title": selected.title, "authors": selected.authors,
        "title_evidence": references(selected.title_evidence_ids),
        "author_evidence": references(selected.author_evidence_ids),
        "publication_year": selected.publication_year, "journal": selected.journal,
        "publication_year_evidence": references(selected.publication_year_evidence_ids),
        "journal_evidence": references(selected.journal_evidence_ids),
    })


def _refresh_structured_verifications(state: dict) -> None:
    """Recheck Crossref records after PDF evidence or validated identity changes."""
    pdf = PDFEvidence.model_validate(state["pdf_evidence"])
    identity = PaperIdentity.model_validate(state.get("paper_identity") or {})
    checked = {}
    for step in state["history"]:
        if step["action"] == "crossref_lookup":
            record = CrossrefRecord.model_validate(step["observation"]["record"])
            checked[record.doi] = step
    state["verifications"] = []
    for doi, step in checked.items():
        record = CrossrefRecord.model_validate(step["observation"]["record"])
        verification = verify_doi_evidence(pdf, identity, record, doi).model_dump()
        step["observation"]["verification"] = verification
        state["verifications"].append(verification)


def _structured_finish_allowed(state: dict) -> bool:
    if state.get("pdf_evidence") is None:
        return False
    if any(item["status"] in ("verified", "verified_external") for item in state.get("verifications", [])):
        return True
    identity = PaperIdentity.model_validate(state.get("paper_identity") or {})
    if not identity.title or not identity.authors:
        return True  # Safe unresolved stop when identity evidence is missing.
    remaining = get_allowed_tool_actions(state)
    return "crossref_lookup" not in remaining


def run_structured_literature_investigation(root: str, pdf_path: str, *,
                                            selector: Callable = choose_structured_decision,
                                            crossref_tool: CrossrefTool | None = None,
                                            max_steps: int = 8,
                                            event_sink: Callable[[str, dict], None] | None = None) -> dict:
    """LLM-directed structured investigation; no document edits or file moves.

    The model chooses tools and PDF identity blocks. Python verifies each DOI.
    """
    if type(max_steps) is not int or not 1 <= max_steps <= 8:
        raise ValueError("max_steps must be between 1 and 8")
    access = ProjectAccess(root)
    source = access.path(pdf_path)
    if not source.is_file() or source.stat().st_nlink > 1 or source.suffix.lower() != ".pdf":
        raise ValueError("Expected a regular project-relative PDF")
    storage = Storage(access)
    storage.initialize()
    log = EventLog(access)
    state: dict = {"history": [], "paper_identity": None,
                   "verifications": [], "attempts": {}, "proposal_attempts": {},
                   "no_progress_count": 0, "rejections": [],
                   "model_usage": {"calls": 0, "prompt_tokens": 0,
                                   "completion_tokens": 0, "total_tokens": 0}}
    state["mcp_tools"] = discover_tools(log)
    record_name = f"literature/structured-{uuid4().hex}.json"
    status = "limit_reached"
    outcome = "unresolved"
    reason = None
    def save_progress() -> None:
        saved = {"status": status, "outcome": outcome, "reason": reason,
                 "state": state, "history": state["history"],
                 "paper_identity": state.get("paper_identity"),
                 "verifications": state.get("verifications", [])}
        if outcome == "no_doi":
            saved["doi"] = None
        storage.write_json(record_name, saved)
    save_progress()
    for _ in range(max_steps):
        context = _structured_decision_context(state, max_steps=max_steps)
        if not _structured_finish_allowed(state):
            context["allowed_actions"].pop("finish", None)
        for attempt in range(2):
            decision = None
            fingerprint = None
            tool_was_executing = False
            decision_context = dict(context)
            if attempt:
                decision_context["rejected_proposal"] = reason
            try:
                if selector is choose_structured_decision:
                    def record_model_event(item: dict) -> None:
                        if item["event"] == "nebius_request":
                            state["model_usage"]["calls"] += 1
                        elif item["event"] == "nebius_usage":
                            usage = state["model_usage"]
                            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                                usage[key] += item.get(key, 0)
                        log.record(item["event"], path=pdf_path,
                                   **{key: value for key, value in item.items() if key != "event"})
                    decision = selector(decision_context, telemetry_sink=record_model_event)
                else:
                    decision = selector(decision_context)
                if not isinstance(decision, dict) or set(decision) != {"kind", "data"}:
                    raise ValueError("Decision needs kind and data")
                fingerprint = hashlib.sha256(json.dumps(
                    decision, sort_keys=True, default=str).encode("utf-8")).hexdigest()
                state["proposal_attempts"][fingerprint] = (
                    state["proposal_attempts"].get(fingerprint, 0) + 1)
                kind = decision["kind"]
                if kind not in context["allowed_submissions"]:
                    raise ValueError("Decision kind is not allowed")
                log.record("structured_decision_proposed", path=pdf_path, kind=kind,
                           action=decision["data"].get("action") if isinstance(decision["data"], dict) else None)
                if event_sink:
                    event_sink("ACTION_PROPOSED", {"kind": kind, "data": decision["data"]})
                if kind == "tool":
                    proposed = ToolAction.model_validate(decision["data"]).root
                    action_name = proposed.action
                    arguments = proposed.arguments.model_dump(exclude_none=True)
                    if action_name not in context["allowed_actions"]:
                        raise ValueError("Action is not allowed in the current state")
                    key = (f"crossref_lookup:{arguments['doi']}:{arguments.get('page_number')}"
                           if action_name == "crossref_lookup" else
                           f"{action_name}:{json.dumps(arguments, sort_keys=True)}")
                    count = state["attempts"].get(key, 0)
                    if count >= (2 if action_name == "crossref_lookup" else 1):
                        raise ValueError("Repeated action made no progress")
                    save_progress()
                    try:
                        tool_was_executing = True
                        result = execute_literature_tool(root, pdf_path, state, decision["data"],
                                                         crossref_tool=crossref_tool)
                    finally:
                        state["attempts"][key] = count + 1
                        save_progress()
                    state = result["state"]
                    tool_was_executing = False
                    if action_name in ("analyze_pdf", "extract_explicit_doi", "crossref_lookup") and state.get("pdf_evidence"):
                        _refresh_structured_verifications(state)
                    if result["status"] == "incomplete":
                        accepted = next((item for item in state["verifications"]
                                         if item["status"] in ("verified", "verified_external")), None)
                        pdf = PDFEvidence.model_validate(state["pdf_evidence"])
                        no_doi = (not accepted and (state.get("paper_identity") or {}).get("title")
                                  and len(pdf.pages) == pdf.page_count
                                  and all(page.status == "ok" for page in pdf.pages)
                                  and not pdf.doi_occurrences and not state.get("doi_inventory")
                                  and not _discovered_dois(state["history"], state.get("doi_inventory", [])))
                        outcome = accepted["status"] if accepted else "no_doi" if no_doi else "unresolved"
                        status = "finished" if outcome in ("verified", "verified_external", "no_doi") else "incomplete"
                        reason = ("DOI evidence verified" if accepted
                                  else "No DOI found in analyzed PDF evidence" if no_doi
                                  else "PDF page budget exhausted with unread pages" if len(pdf.pages) == 3
                                  and pdf.page_count > 3 and not pdf.doi_occurrences
                                  else "Identity or DOI evidence remains unresolved")
                        issues = [note for item in state["verifications"]
                                  for note in item["reasons"]]
                        verified_record = None
                        if accepted:
                            verified_record = next(
                                (item["observation"]["record"]
                                 for item in reversed(state["history"])
                                 if item["action"] == "crossref_lookup"
                                 and item["observation"]["record"]["doi"] == accepted["candidate_doi"]),
                                None,
                            )
                        state["history"][-1]["observation"] = InvestigationResult(
                            source_pdf=pdf_path,
                            status=outcome,
                            verified_doi=accepted["candidate_doi"] if accepted else None,
                            crossref_record=verified_record,
                            verification=accepted,
                            unresolved_issues=list(dict.fromkeys(issues)),
                            completion_reason=reason,
                        ).model_dump()
                    else:
                        reason = None
                elif kind == "paper_identity":
                    pdf = PDFEvidence.model_validate(state["pdf_evidence"])
                    identity = _resolve_paper_identity(decision["data"], pdf)
                    if identity.model_dump() == state.get("paper_identity"):
                        raise ValueError("Repeated identity made no progress")
                    state = {**state, "paper_identity": identity.model_dump(),
                             "history": [*state["history"], {"action": "paper_identity",
                                       "arguments": {}, "observation": identity.model_dump()}]}
                    _refresh_structured_verifications(state)
                    reason = None
                save_progress()
                state["no_progress_count"] = 0
                break
            except (ActionSelectionError, ValidationError, ValueError, CrossrefError) as exc:
                reason = getattr(exc, "code", str(exc))[:200]
                state["no_progress_count"] += 1
                state["rejections"].append({"reason": reason,
                                            "kind": decision.get("kind") if isinstance(decision, dict) else None,
                                            "proposal_hash": fingerprint})
                log.record("structured_decision_rejected", path=pdf_path, reason=reason)
                if event_sink:
                    event_sink("ACTION_REJECTED", {"reason": reason})
                save_progress()
                if attempt:
                    status = "blocked"
                    technical_codes = {"unreadable_pdf", "network_error", "invalid_response",
                                       "http_error", "rate_limited", "response_too_large"}
                    outcome = ("technical_failure" if isinstance(exc, ActionSelectionError)
                               or getattr(exc, "code", "") in technical_codes
                               or (tool_was_executing and isinstance(exc, ValidationError))
                               else "unresolved")
                    if outcome == "unresolved" and state["no_progress_count"] >= 2:
                        reason = "no_progress"
                    break
        if status in ("finished", "incomplete", "blocked"):
            break
    if status == "limit_reached":
        reason = "investigation_budget_exhausted"
        if any(item["status"] in ("verified", "verified_external") for item in state["verifications"]):
            outcome = next(item["status"] for item in state["verifications"]
                           if item["status"] in ("verified", "verified_external"))
    save_progress()
    result = json.loads(access.state_path(record_name).read_text(encoding="utf-8"))
    log.record("structured_investigation_finished", path=pdf_path, status=status,
               outcome=outcome, reason=reason, actions=len(state["history"]))
    return result


def scan(root: str) -> dict:
    access = ProjectAccess(root)
    storage = Storage(access)
    storage.initialize()
    log = EventLog(access)
    scan_id = uuid4().hex
    log.record("scan_started", scan_id=scan_id)
    try:
        report = scan_project(access, log)
        report["scan_id"] = scan_id
        storage.write_json(f"scans/{scan_id}.json", report)
        storage.write_json("scans/latest.json", report)
        log.record("scan_finished", scan_id=scan_id, files=len(report["files"]),
                   experiments=len(report["experiments"]), complete=report["complete"])
        return report
    except (OSError, ValueError) as exc:
        log.record("scan_failed", scan_id=scan_id, error=str(exc))
        raise


def watch_pdfs(root: str, *, interval: int = 60) -> None:
    """Poll the selected project until interrupted; log stable new PDFs."""
    if type(interval) is not int or interval <= 0:
        raise ValueError("Polling interval must be a positive number of seconds")
    access = ProjectAccess(root)
    storage = Storage(access)
    storage.initialize()
    log = EventLog(access)
    state_name = "literature/watch_state.json"
    while True:
        state_path = access.state_path(state_name)
        if state_path.exists():
            if state_path.stat().st_nlink > 1:
                raise ValueError("Refusing to read hard-linked PDF watch state")
            if state_path.stat().st_size > 2_000_000:
                raise ValueError("PDF watch state exceeds the size limit")
            try:
                previous = json.loads(state_path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError("Invalid PDF watch state") from exc
        else:
            previous = None
        report = scan_project(access, log)
        if report["complete"]:
            state, discovered, removed = reconcile_pdfs(report, previous)
            storage.write_json(state_name, state)
            for path in discovered:
                log.record("paper_detected", path=path)
                print(f"New PDF: {path}", flush=True)
            for path in removed:
                log.record("paper_missing", path=path)
                print(f"Missing PDF: {path}", flush=True)
        else:
            log.record("pdf_watch_scan_incomplete", errors=len(report["errors"]))
        time.sleep(interval)


def _file_verified_paper(access: ProjectAccess, storage: Storage, log: EventLog,
                         literature_dir: str, name: str) -> str | None:
    """Resume a saved record's filing without rerunning the model."""
    record_path = access.state_path(name)
    record = json.loads(record_path.read_text(encoding="utf-8"))
    result = record["investigation"]
    if (result.get("status") == "finished" and result.get("outcome") in ("verified", "verified_external")
            and "open_access" not in result):
        verified = _verified_paper(result)
        if verified is not None:
            result["open_access"] = OpenAlexTool(log).lookup(verified["doi"])
            storage.write_json(name, record)
    paper = _verified_paper(record["investigation"])
    if result.get("outcome") == "verified_external":
        return None
    if (record["investigation"].get("status") != "finished" or paper is None
            or paper["open_access"]["status"] not in ("open_access", "closed_access")):
        return None
    folder = "Open Access" if paper["open_access"]["status"] == "open_access" else "Closed Access"
    source_path = access.path(record["source_pdf"])
    if record.get("filing_target"):
        destination_relative = record["filing_target"]
    elif source_path.parent == access.path(Path(literature_dir) / folder) and source_path.name.endswith(f"-{record['sha256']}.pdf"):
        destination_relative = record["source_pdf"]
    else:
        destination_relative = (Path(literature_dir) / folder /
                                f"{source_path.stem}-{record['sha256']}.pdf").as_posix()
        record["filing_target"] = destination_relative
        storage.write_json(name, record)
    destination = access.path(destination_relative)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if record["source_pdf"] != destination_relative:
        if source_path.exists():
            if destination.exists():
                raise FileExistsError(f"Refusing to overwrite {destination_relative}")
            if source_path.stat().st_nlink != 1:
                raise ValueError("Refusing to move a hard-linked PDF")
            if hashlib.sha256(source_path.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError("PDF changed since investigation")
            os.rename(source_path, destination)
        elif not destination.is_file():
            raise FileNotFoundError("Neither source nor filed PDF exists")
        if destination.stat().st_nlink != 1 or hashlib.sha256(destination.read_bytes()).hexdigest() != record["sha256"]:
            raise ValueError("Filed PDF content does not match investigation")
        record["source_pdf"] = destination_relative
        storage.write_json(name, record)
        log.record("paper_filed", path=destination_relative, status=paper["open_access"]["status"])
    return destination_relative


def _postprocess_literature(access: ProjectAccess, storage: Storage, log: EventLog,
                            literature_dir: str, state: dict, record_name: str) -> dict:
    """Classify, file and index a saved investigation using the watcher path."""
    filing_error = None
    try:
        _file_verified_paper(access, storage, log, literature_dir, record_name)
    except (OSError, ValueError, KeyError) as exc:
        filing_error = type(exc).__name__
        log.record("paper_filing_error", record=record_name, code=filing_error)
    record = json.loads(access.state_path(record_name).read_text(encoding="utf-8"))
    result = record["investigation"]
    verified = result.get("status") == "finished" and _verified_paper(result) is not None
    access_status = (result.get("open_access") or {}).get("status", "unknown") if verified else "not_attempted"
    if verified and filing_error and "open_access" not in result:
        access_status = "failed"
    try:
        index_path = access.path(Path(literature_dir) / "Paper_Metadata.ris")
        if index_path.exists() and (not index_path.is_file() or index_path.stat().st_nlink != 1):
            raise ValueError("Paper RIS path is not a regular file")
        before = index_path.read_bytes() if index_path.exists() else None
        _write_paper_index(access, literature_dir, state)
        if verified:
            if index_path.exists() and (not index_path.is_file() or index_path.stat().st_nlink != 1):
                raise ValueError("Paper RIS path is not a regular file")
            after = index_path.read_bytes() if index_path.exists() else None
            paper = _verified_paper(result)
            expected = {f"DO  - {paper['doi'].casefold()}",
                        f"N1  - ENCORE-SHA256: {record['sha256']}",
                        f"N1  - ENCORE-PDF: {' '.join(record['source_pdf'].split())}"}
            if paper.get("verification"):
                expected.add(_verification_note(record["sha256"], paper["verification"]))
            entry = next((item for item in _ris_fields(after.decode("utf-8"))
                          if expected <= set(item)), None) if after is not None else None
            previous_entry = next((item for item in _ris_fields(before.decode("utf-8"))
                                   if expected <= set(item)), None) if before is not None else None
            ris_status = ("updated" if entry != previous_entry else "unchanged") if entry else "skipped"
        else:
            ris_status = "not_attempted"
    except (OSError, ValueError, KeyError) as exc:
        ris_status = "failed"
        log.record("paper_index_error", record=record_name, code=type(exc).__name__)
    filing_status = ("not_required" if verified and result.get("outcome") == "verified_external" else
                     "failed" if filing_error else "completed" if access_status in
                     ("open_access", "closed_access") else "not_attempted")
    return {"investigation": result["status"],
            "doi_verification": result.get("outcome") or ("verified" if verified else "not_attempted"),
            "access_classification": access_status,
            "pdf_filing": filing_status, "ris_update": ris_status,
            "overall": "completed" if verified and access_status in ("open_access", "closed_access")
            and filing_status in ("completed", "not_required")
            and ris_status in ("updated", "unchanged") else "incomplete", "current_pdf": record["source_pdf"]}


def investigate_literature(root: str, pdf_path: str) -> dict:
    """Investigate one PDF and complete the same post-processing as the watcher."""
    access = ProjectAccess(root)
    storage = Storage(access)
    storage.initialize()
    log = EventLog(access)
    files = ProjectFiles(access, log)
    digest = hashlib.sha256(files.read_bytes(pdf_path, 30_000_000)).hexdigest()
    result = run_structured_literature_investigation(root, pdf_path)
    stages = {"investigation": result["status"], "doi_verification": result.get("outcome", "not_attempted"),
              "access_classification": "not_attempted",
              "pdf_filing": "not_attempted", "ris_update": "not_attempted", "overall": "incomplete"}
    if result.get("status") != "finished" or _verified_paper(result) is None:
        return {"investigation": result, "stages": stages}
    if hashlib.sha256(files.read_bytes(pdf_path, 30_000_000)).hexdigest() != digest:
        raise ValueError("PDF changed during investigation")
    source = access.path(pdf_path)
    directory = source.parent
    if directory.name in ("Open Access", "Closed Access"):
        directory = directory.parent
    literature_dir = directory.relative_to(access.root).as_posix()
    record_name = f"literature/{digest}.json"
    record_path = access.state_path(record_name)
    previous = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else None
    storage.write_json(record_name, {"schema_version": 1, "source_pdf": pdf_path, "sha256": digest,
        "investigated_at": utc_now(), "investigation": result,
        "previous_investigations": ([*previous.get("previous_investigations", []), previous["investigation"]]
                                    if previous else [])})
    state_path = access.state_path("literature/monitor_state.json")
    if state_path.exists():
        if state_path.stat().st_nlink > 1 or state_path.stat().st_size > 2_000_000:
            raise ValueError("Invalid Literature monitor state file")
        state = json.loads(state_path.read_text(encoding="utf-8"))
    else:
        report = scan_project(access, log, Path(literature_dir))
        if not report["complete"]:
            raise ValueError("Literature scan incomplete; monitor state not initialized")
        now = time.time_ns()
        observed = {item["path"]: {"signature": [item["size_bytes"], item["modified_ns"]],
                                   "first_seen_ns": now}
                    for item in report["files"] if item["path"].lower().endswith(".pdf")}
        state = {"schema_version": 1, "observed": observed, "processed": {},
                 "ignored": {path: entry["signature"] for path, entry in observed.items()},
                 "retry": {}, "auto_retry_attempts": {}}
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not isinstance(state.get("observed"), dict) or not isinstance(state.get("processed"), dict)):
        raise ValueError("Invalid Literature monitor state")
    state["processed"][digest] = record_name
    state.get("retry", {}).pop(digest, None)
    storage.write_json("literature/monitor_state.json", state)
    stages = _postprocess_literature(access, storage, log, literature_dir, state, record_name)
    saved = json.loads(record_path.read_text(encoding="utf-8"))
    return {"investigation": saved["investigation"], "stages": stages, "record": record_name}


def retry_failed_literature(root: str, *, literature_dir: str = "Literature",
                            pdf_path: str | None = None) -> list[str]:
    """Mark only unresolved saved investigations for one controlled watcher retry."""
    access = ProjectAccess(root)
    literature = access.path(literature_dir)
    if not literature.is_dir():
        raise ValueError("Project must contain a Literature folder")
    target = access.path(pdf_path) if pdf_path is not None else None
    if target is not None and (not target.is_file() or target.suffix.lower() != ".pdf"
                               or not target.is_relative_to(literature)
                               or target.stat().st_nlink != 1):
        raise ValueError("Expected a regular PDF in the selected Literature folder")
    storage = Storage(access)
    state_path = access.state_path("literature/monitor_state.json")
    if not state_path.is_file():
        raise ValueError("Literature watcher has not been initialized")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    if state.get("schema_version") != 1 or not isinstance(state.get("processed"), dict):
        raise ValueError("Invalid Literature monitor state")
    retry = state.setdefault("retry", {})
    paths = []
    for digest, name in state["processed"].items():
        record = json.loads(access.state_path(name).read_text(encoding="utf-8"))
        path = record["source_pdf"]
        if target is not None and access.path(path) != target:
            continue
        if (record["investigation"]["status"] in ("blocked", "incomplete", "limit_reached")
                and access.path(path).is_file()
                and access.path(path).is_relative_to(literature)
                and (target is None or hashlib.sha256(target.read_bytes()).hexdigest() == digest)):
            retry[digest] = True
            paths.append(path)
    if target is not None and not paths:
        raise ValueError("PDF has no unfinished saved investigation for its current content")
    storage.write_json("literature/monitor_state.json", state)
    return paths


def poll_literature_once(root: str, *, interval: int = 60, now_ns: int | None = None,
                         literature_dir: str = "Literature",
                         dispatcher: Callable | None = None,
                         event_sink: Callable[[str, dict], None] | None = None) -> list[dict]:
    """Scan only Literature; dispatch stable, previously unprocessed PDF content."""
    if type(interval) is not int or interval <= 0:
        raise ValueError("Polling interval must be a positive number of seconds")
    access = ProjectAccess(root)
    literature = access.path(literature_dir)
    if not literature.is_dir():
        raise ValueError("Project must contain a Literature folder")
    storage = Storage(access)
    storage.initialize()
    log = EventLog(access)
    state_name = "literature/monitor_state.json"
    state_path = access.state_path(state_name)
    first_start = not state_path.exists()
    if not first_start:
        if state_path.stat().st_nlink > 1 or state_path.stat().st_size > 2_000_000:
            raise ValueError("Invalid Literature monitor state file")
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if (state.get("schema_version") != 1 or not isinstance(state.get("observed"), dict)
                or not isinstance(state.get("processed"), dict)):
            raise ValueError("Invalid Literature monitor state")
    else:
        state = {"schema_version": 1, "observed": {}, "processed": {}, "ignored": {},
                 "retry": {}, "auto_retry_attempts": {}}
    state.setdefault("retry", {})
    state.setdefault("auto_retry_attempts", {})
    for name in state["processed"].values():
        try:
            _file_verified_paper(access, storage, log, literature_dir, name)
        except (OSError, ValueError, KeyError) as exc:
            log.record("paper_filing_error", record=name, code=type(exc).__name__)
    try:
        _write_paper_index(access, literature_dir, state)
    except (OSError, ValueError, KeyError) as exc:
        log.record("paper_index_error", code=type(exc).__name__)
    report = scan_project(access, log, Path(literature_dir))
    if not report["complete"]:
        log.record("literature_scan_incomplete", errors=len(report["errors"]))
        return []
    now = time.time_ns() if now_ns is None else now_ns
    if first_start:
        state["observed"] = {item["path"]: {
            "signature": [item["size_bytes"], item["modified_ns"]],
            "first_seen_ns": now,
        } for item in report["files"] if item["path"].lower().endswith(".pdf")}
        state["ignored"] = {path: entry["signature"] for path, entry in state["observed"].items()}
        storage.write_json(state_name, state)
        return []
    previous = state["observed"]
    current = {}
    ready = []
    for item in report["files"]:
        path = item["path"]
        name = Path(path).name
        lower_name = name.lower()
        if (not lower_name.endswith(".pdf") or name.startswith((".", "~"))
                or lower_name.endswith((".tmp.pdf", ".part.pdf", ".partial.pdf", ".download.pdf"))):
            continue
        signature = [item["size_bytes"], item["modified_ns"]]
        if state.get("ignored", {}).get(path) == signature:
            current[path] = previous[path]
            continue
        state.get("ignored", {}).pop(path, None)
        before = previous.get(path)
        first_seen = before["first_seen_ns"] if isinstance(before, dict) and before.get("signature") == signature else now
        current[path] = {"signature": signature, "first_seen_ns": first_seen}
        if isinstance(before, dict) and before.get("signature") == signature and before.get("sha256"):
            current[path]["sha256"] = before["sha256"]
        if now - first_seen >= interval * 1_000_000_000:
            ready.append((path, signature))
    state["observed"] = current
    state["ignored"] = {path: signature for path, signature in state.get("ignored", {}).items()
                        if path in current}
    storage.write_json(state_name, state)
    results = []
    for path, signature in ready:
        try:
            digest = state["observed"][path].get("sha256")
            data = None
            if digest is None:
                data = ProjectFiles(access, log).read_bytes(path, 30_000_000)
                digest = hashlib.sha256(data).hexdigest()
                state["observed"][path]["sha256"] = digest
                storage.write_json(state_name, state)
            record_name = f"literature/{digest}.json"
            previous_record = (json.loads(access.state_path(record_name).read_text(encoding="utf-8"))
                               if access.state_path(record_name).exists() else None)
            unfinished = (previous_record is not None and
                          previous_record["investigation"]["status"] in
                          ("blocked", "incomplete", "limit_reached"))
            auto_retry = unfinished and state["auto_retry_attempts"].get(digest, 0) < 1
            explicit_retry = unfinished and state["retry"].get(digest)
            if previous_record is not None and not explicit_retry and not auto_retry:
                if state["processed"].get(digest) != record_name:
                    state["processed"][digest] = record_name
                    storage.write_json(state_name, state)
                    try:
                        _file_verified_paper(access, storage, log, literature_dir, record_name)
                        _write_paper_index(access, literature_dir, state)
                    except (OSError, ValueError, KeyError) as exc:
                        log.record("paper_filing_error", path=path, code=type(exc).__name__)
                continue
            if data is None:
                data = ProjectFiles(access, log).read_bytes(path, 30_000_000)
            if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
                log.record("paper_not_ready", path=path, code="incomplete_pdf")
                continue
            with PdfReader(BytesIO(data)) as reader:
                if reader.is_encrypted or len(reader.pages) == 0:
                    log.record("paper_not_ready", path=path, code="unreadable_pdf")
                    continue
            if auto_retry and not explicit_retry:
                state["auto_retry_attempts"][digest] = 1
                storage.write_json(state_name, state)
            details = {"path": path, "sha256": digest}
            log.record("PAPER_ADDED", **details)
            if event_sink:
                event_sink("PAPER_ADDED", details)
            try:
                result = (run_structured_literature_investigation(root, path, event_sink=event_sink)
                          if dispatcher is None else dispatcher(root, path))
            except (OSError, ValueError) as exc:
                result = {"status": "blocked", "history": [], "page_reads": 0,
                          "crossref_lookups": 0, "missing_fields": [],
                          "reason": getattr(exc, "code", type(exc).__name__)}
                log.record("literature_investigation_error", path=path, code=result["reason"])
            after = access.path(path).stat()
            if ([after.st_size, after.st_mtime_ns] != signature
                    or hashlib.sha256(ProjectFiles(access, log).read_bytes(path, 30_000_000)).hexdigest() != digest):
                log.record("paper_changed_during_investigation", path=path)
                continue
            storage.write_json(record_name, {"schema_version": 1, "source_pdf": path,
                                             "sha256": digest, "investigated_at": utc_now(),
                                             "investigation": result,
                                             "previous_investigations": (
                                                 [*previous_record.get("previous_investigations", []),
                                                  previous_record["investigation"]]
                                                 if previous_record else [])})
            state["processed"][digest] = record_name
            state["retry"].pop(digest, None)
            storage.write_json(state_name, state)
            stages = _postprocess_literature(access, storage, log, literature_dir, state, record_name)
            log.record("literature_investigation_saved", path=path, status=result["status"],
                       record=record_name)
            saved = json.loads(access.state_path(record_name).read_text(encoding="utf-8"))
            results.append({"path": path, "current_pdf": saved["source_pdf"],
                            "record": record_name, "result": saved["investigation"], "stages": stages})
        except (OSError, ValueError, PyPdfError) as exc:
            log.record("paper_monitor_error", path=path, code=getattr(exc, "code", type(exc).__name__))
    return results


def watch_literature(root: str, *, interval: int = 60,
                     literature_dir: str = "Literature",
                     structured: bool = False,
                     poll: Callable = poll_literature_once,
                     sleep: Callable = time.sleep,
                     output: Callable = print) -> None:
    """Run the Literature event loop until Ctrl+C."""
    if not ProjectAccess(root).path(literature_dir).is_dir():
        raise ValueError("Project must contain a Literature folder")
    output(f"Initializing Literature monitor for {literature_dir} in {root}...")
    def announce(event: str, details: dict) -> None:
        if event == "PAPER_ADDED":
            output(f"{event}: {details['path']}")
        elif event == "ACTION_PROPOSED":
            if "kind" in details:
                output(f"  proposed: {details['kind']} {details['data']}")
            else:
                output(f"  proposed: {details['action']} {details['arguments']}")
        elif event == "ACTION_REJECTED":
            output(f"  rejected: {details.get('action')} ({details.get('code', details.get('reason'))})")
    try:
        ready_message_sent = False
        while True:
            options = {"interval": interval, "literature_dir": literature_dir,
                       "event_sink": announce}
            for item in poll(root, **options):
                result = item["result"]
                for verification in result.get("verifications", []):
                    output(f"  DOI verification: {verification['status']}")
                if result.get("open_access"):
                    output(f"  OpenAlex: {result['open_access']['status']}")
                for stage, value in item.get("stages", {}).items():
                    if stage != "current_pdf":
                        output(f"  {stage}: {value}")
                output(f"  status: {result['status']}; record: .agent/{item['record']}")
                if item.get("current_pdf") and item["current_pdf"] != item.get("path"):
                    output(f"  filed: {item['current_pdf']}")
            if not ready_message_sent:
                output(f"Watching {literature_dir} every {interval} seconds. Add PDFs now; press Ctrl+C to stop.")
                ready_message_sent = True
            sleep(interval)
    except KeyboardInterrupt:
        output("Stopped watching Literature.")
