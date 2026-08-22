import json
from pathlib import Path

import pytest

from target_mcp.spec import load_spec, SpecError
from target_mcp.ingest import parse_text, parse_pdf, build_bundle
from target_mcp.assess import build_judge_request, finalize_assessment, VerdictValidationError

REPO_PARENT = Path(__file__).resolve().parents[2]
BMJ_PDF = REPO_PARENT / "bmj-2025-087179.full.pdf"

FAKE_PAPER = """Emulating a target trial of drug A versus drug B

Abstract
We emulated a target trial using observational claims data to estimate the
effect of initiating drug A versus drug B on mortality. Hazard ratio 0.85
(95% CI 0.7 to 1.0) under the assumption of no unmeasured confounding.

Introduction
Prior evidence is limited. We summarize the causal question: among adults
with condition X, what is the effect of initiating drug A versus drug B on
5-year mortality?

Methods
Eligibility criteria required age over 40 and a new diagnosis of condition X.
Follow-up started at treatment assignment (time zero) and ended at death,
disenrollment, or five years. We adjusted for baseline confounders using
inverse probability weighting.

Results
Of 120000 individuals assessed for eligibility, 45000 were eligible and
assigned: 20000 to drug A and 25000 to drug B. The hazard ratio was 0.85
(95% CI 0.7 to 1.0).

Discussion
Findings are compatible with a protective effect under our identifying
assumptions. Residual confounding remains possible.
"""


def test_spec_loads_and_counts():
    spec = load_spec()
    assert len(spec["items"]) == 39
    assert {i["item_no"] for i in spec["items"]} == set(range(1, 22))
    # pairing symmetry is enforced at load; check one pair explicitly
    by_id = {i["id"]: i for i in spec["items"]}
    assert by_id["6g"]["paired_with"] == ["7g.i", "7g.ii"]
    assert by_id["7g.i"]["paired_with"] == ["6g"]


def test_unknown_version_raises():
    with pytest.raises(SpecError):
        load_spec("target-9.9.9")


def test_parse_text_sections_and_locate():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    names = [s.name for s in sm.sections]
    for required in ("abstract", "introduction", "methods", "results", "discussion"):
        assert required in names
    span = sm.locate("Follow-up started at treatment assignment (time zero)")
    assert span is not None
    assert sm.section_at(span[0]) == "methods"
    # whitespace-insensitive matching across the collapsed form
    assert sm.locate("effect of initiating   drug A\nversus drug B") is not None
    assert sm.locate("this text does not exist anywhere") is None


@pytest.mark.skipif(not BMJ_PDF.exists(), reason="reference PDF not present")
def test_parse_real_pdf():
    sm = parse_pdf(BMJ_PDF)
    assert sm.n_pages == 10
    assert {s.name for s in sm.sections} >= {"abstract", "introduction", "methods"}
    assert sm.protocol_table_detected
    q = sm.locate("immortal time bias and other self-inflicted injuries")
    assert q is not None


def _full_verdicts(request, sm):
    """Synthetic verdict set: a handful of leaves reported with real quotes,
    everything else not_reported."""
    quote_by_leaf = {
        "6d": "Follow-up started at treatment assignment (time zero)",
        "7d": "ended at death,\ndisenrollment, or five years",
        "6f": "effect of initiating drug A versus drug B on mortality",
        "7f": "The hazard ratio was 0.85",
        "6g": "assumption of no unmeasured confounding",
        "7g.i": "adjusted for baseline confounders using\ninverse probability weighting",
    }
    items = []
    for lid in request["leaf_ids"]:
        if lid in quote_by_leaf:
            items.append({"id": lid, "verdict": "reported", "confidence": 0.9,
                          "rationale": "stated", "evidence_quotes": [quote_by_leaf[lid]]})
        else:
            items.append({"id": lid, "verdict": "not_reported", "confidence": 0.8,
                          "rationale": "absent"})
    return items


def test_finalize_resolves_evidence_and_rolls_up():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    assert len(request["leaf_ids"]) == 39 and not request["excluded_leaves"]
    result = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    assert result["full_text_available"] is True
    assert result["unresolved_evidence_leaves"] == []
    ev = next(i for i in result["items"] if i["id"] == "6d")["evidence"][0]
    assert ev["resolved"] and ev["section"] == "methods"
    # section rollups tally verdicts per section
    assert result["section_rollups"]["methods"]["reported"] >= 1


def test_evidence_required_for_reported():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    verdicts = _full_verdicts(request, sm)
    verdicts[0]["verdict"] = "reported"
    verdicts[0].pop("evidence_quotes", None)
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, verdicts, request, mode="judge")


def test_not_applicable_only_on_conditional_leaves():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    verdicts = _full_verdicts(request, sm)
    for v in verdicts:
        if v["id"] == "12":  # always-applicable leaf
            v["verdict"] = "not_applicable"
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, verdicts, request, mode="judge")


def test_coverage_mismatch_raises():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    with pytest.raises(VerdictValidationError):
        finalize_assessment(sm, _full_verdicts(request, sm)[:-1], request, mode="judge")


def test_abstract_only_gating():
    abstract_only = FAKE_PAPER.split("Introduction")[0]
    sm = parse_text(abstract_only, manuscript_id="fake-abs")
    request = build_judge_request(sm)
    assert set(request["leaf_ids"]) == {"1a", "1b", "1c"}
    assert len(request["excluded_leaves"]) == 36
    items = [{"id": lid, "verdict": "not_reported", "confidence": 0.7, "rationale": "x"}
             for lid in request["leaf_ids"]]
    result = finalize_assessment(sm, items, request, mode="judge")
    assert result["full_text_available"] is False
    # the 36 non-abstract leaves are excluded, not scored
    assert len(result["excluded_leaves"]) == 36


def test_build_bundle_source_tagging_and_resolution():
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl_text = ("Supplementary Table S1. Target trial specification.\n"
                  "Causal contrasts: intention-to-treat effect and per-protocol effect.\n"
                  "Identifying assumption: conditional exchangeability given baseline covariates.")
    bundle = build_bundle(main, [("suppl.pdf", suppl_text, 2)], supplement_status="user_provided")

    assert bundle.supplement_status == "user_provided"
    assert any(s.source == "supplement:suppl.pdf" for s in bundle.sections)
    assert {d["kind"] for d in bundle.documents} == {"main", "supplement"}
    # a quote unique to the supplement resolves and is tagged to its source
    span = bundle.locate("intention-to-treat effect and per-protocol effect")
    assert span is not None
    assert bundle.source_at(span[0]) == "supplement:suppl.pdf"
    # a quote from the main text still resolves and is tagged main
    mspan = bundle.locate("adjusted for baseline confounders")
    assert mspan is not None and bundle.source_at(mspan[0]) == "main"


def test_supplement_supplies_leaf_and_source_tagged_evidence():
    # Main text lacks the estimand statement; supplement supplies it.
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl = "Causal contrasts of interest: the intention-to-treat effect of drug A versus drug B."
    bundle = build_bundle(main, [("s1.pdf", suppl, 1)], supplement_status="user_provided")
    request = build_judge_request(bundle)
    verdicts = []
    for lid in request["leaf_ids"]:
        if lid == "6f":
            verdicts.append({"id": lid, "verdict": "reported", "confidence": 0.9,
                             "rationale": "estimand named in supplement",
                             "evidence_quotes": ["the intention-to-treat effect of drug A versus drug B"]})
        else:
            verdicts.append({"id": lid, "verdict": "reported", "confidence": 0.8,
                             "rationale": "x", "evidence_quotes": ["effect of initiating drug A versus drug B"]})
    result = finalize_assessment(bundle, verdicts, request, mode="scaffold")
    ev = next(i for i in result["items"] if i["id"] == "6f")["evidence"][0]
    assert ev["resolved"] and ev["source_document"] == "supplement:s1.pdf"
    assert result["supplement_status"] == "user_provided"


def test_aggregate_corpus():
    from target_mcp.corpus import aggregate_corpus
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    # paper A: 6g reported; paper B: 6g not_reported
    a = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    a["manuscript_id"] = "A"
    vb = _full_verdicts(request, sm)
    for v in vb:
        if v["id"] == "6g":
            v["verdict"] = "not_reported"
            v.pop("evidence_quotes", None)
    b = finalize_assessment(sm, vb, request, mode="judge")
    b["manuscript_id"] = "B"
    for x in (a, b):
        x["supplement_status"] = "none_exists"
    summ = aggregate_corpus([a, b])
    assert summ["n_papers"] == 2
    g6 = next(r for r in summ["per_leaf"] if r["id"] == "6g")
    assert g6["reported"] == 1 and g6["not_reported"] == 1
    assert g6["reported_rate"] == 0.5
    assert summ["coverage"]["evidence_resolution_rate"] == 1.0


def test_validation_harness():
    from target_mcp.validate import build_coding_sheet, compare
    sm = parse_text(FAKE_PAPER, manuscript_id="P1")
    request = build_judge_request(sm)
    instr = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    instr["manuscript_id"] = "P1"

    # blind coding sheet: no instrument verdicts leaked, one row per scored leaf
    sheet = build_coding_sheet([instr], blind=True)
    assert len(sheet) == 1 and sheet[0]["manuscript_id"] == "P1"
    assert all("_instrument_verdict" not in r for r in sheet[0]["items"])
    assert {r["id"] for r in sheet[0]["items"]} == set(request["leaf_ids"])

    # a human coding that agrees on everything except 6f (human: partial)
    human_items = []
    for i in instr["items"]:
        v = i["verdict"]
        if i["id"] == "6f":
            v = "partial"
        human_items.append({"id": i["id"], "verdict": v, "note": "coded"})
    human = {"manuscript_id": "P1", "spec_version": instr["spec_version"], "items": human_items}

    result = compare([instr], [human])
    assert result["n_papers"] == 1
    assert result["n_disagreements"] == 1
    d = result["disagreements"][0]
    assert d["id"] == "6f" and d["instrument_verdict"] == "reported" and d["human_verdict"] == "partial"
    # disagreement carries the instrument's evidence span for adjudication
    assert d["instrument_evidence"] and d["instrument_evidence"][0]["resolved"]
    # 6f leaf: instrument=reported, human=partial -> a false positive for "reported"
    row6f = next(r for r in result["per_leaf"] if r["id"] == "6f")
    assert row6f["binary_reported"]["fp"] == 1
    assert row6f["raw_agreement"] == 0.0
    # a leaf both coded 'reported' shows perfect agreement
    row6d = next(r for r in result["per_leaf"] if r["id"] == "6d")
    assert row6d["raw_agreement"] == 1.0


def test_render_checklist_enriched():
    from target_mcp.render import render_checklist, OFFICIAL_TEXT
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    request = build_judge_request(sm)
    result = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")

    report = render_checklist(result)
    # one row per encoded leaf, in checklist order, all officially worded
    assert len(report["rows"]) == 39
    assert [r["id"] for r in report["rows"]] == request["leaf_ids"]
    assert all(r["official_text"] == OFFICIAL_TEXT[r["id"]] for r in report["rows"])

    # a reported leaf carries its resolved location, not "Not reported"
    row6d = next(r for r in report["rows"] if r["id"] == "6d")
    assert row6d["verdict"] == "reported"
    assert row6d["location"] == "Methods"
    # a not_reported leaf reads "Not reported"
    row2 = next(r for r in report["rows"] if r["id"] == "2")
    assert row2["verdict"] == "not_reported" and row2["location"] == "Not reported"

    assert report["completeness"]["reported"] == 6
    assert "floor" not in report  # the critical floor was removed
    assert "(TARGET) Checklist" in report["markdown"]
    assert "Black Swan Causal Labs — Completeness Assessment" in report["markdown"]
    assert "third-party" not in report["markdown"].lower()  # framing removed
    assert "Location reported" in report["markdown"]


def test_render_checklist_official_view_and_supplement_location():
    from target_mcp.render import render_checklist
    main = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    suppl = "Causal contrasts of interest: the intention-to-treat effect of drug A versus drug B."
    bundle = build_bundle(main, [("s1.pdf", suppl, 1)], supplement_status="user_provided")
    request = build_judge_request(bundle)
    verdicts = []
    for lid in request["leaf_ids"]:
        if lid == "6f":
            verdicts.append({"id": lid, "verdict": "reported", "confidence": 0.9,
                             "rationale": "estimand named in supplement",
                             "evidence_quotes": ["the intention-to-treat effect of drug A versus drug B"]})
        else:
            verdicts.append({"id": lid, "verdict": "not_reported", "confidence": 0.8,
                             "rationale": "absent"})
    result = finalize_assessment(bundle, verdicts, request, mode="scaffold")

    # supplement-sourced evidence surfaces as a Supplement location
    report = render_checklist(result)
    row6f = next(r for r in report["rows"] if r["id"] == "6f")
    assert row6f["location"] == "Supplement — s1.pdf"

    # official view drops the verdict/evidence columns from the table header
    official = render_checklist(result, view="official")
    assert "| Verdict |" not in official["markdown"]
    assert "Evidence & rationale" not in official["markdown"]
    assert "| Verdict |" in render_checklist(result)["markdown"]  # present in enriched
    assert "Location reported" in official["markdown"]


def test_path_like_but_missing_raises_not_silently_ingested():
    from target_mcp.ingest import parse_document
    # a path that doesn't resolve must RAISE, not become a 30-char "manuscript"
    with pytest.raises(FileNotFoundError):
        parse_document("other pubs/Nonexistent Paper 2024.pdf")
    with pytest.raises(FileNotFoundError):
        parse_document("/absolute/missing/paper.docx")
    # genuine inline text is still parsed as text, not mistaken for a path
    sm = parse_document(FAKE_PAPER)
    assert len(sm.full_text) > 500
    assert "methods" in {s.name for s in sm.sections}


def test_extraction_guards():
    from target_mcp.ingest import (_assert_plausible, ExtractionError,
                                   _too_sparse, _looks_like_path)
    # a paged doc that resolves to near-nothing fails loudly
    with pytest.raises(ExtractionError):
        _assert_plausible("   ", 12, "scan.pdf")
    _assert_plausible("x" * 300, 3, "ok.pdf")  # plausible -> no raise
    _assert_plausible("short but no page count", None, "text")  # non-paged -> no raise
    assert _too_sparse([""] * 10) is True
    assert _too_sparse(["word " * 60]) is False
    assert _looks_like_path("/abs/paper.pdf") and _looks_like_path("folder/p.docx")
    assert not _looks_like_path("We emulated a target trial of drug A versus B in adults.")


def test_space_starved_pdf_triggers_word_boundary_repair(monkeypatch):
    """Some publisher PDFs position every glyph instead of emitting spaces, so
    the text layer extracts run-together. Evidence quotes are rendered verbatim
    from that text, so the repair pass must recover word boundaries — and must
    leave a normally-spaced extraction untouched."""
    from target_mcp import ingest

    starved = ["Weconductedacomparativeeffectivenessstudyusingtargettrialemulation." * 4]
    spaced = ["We conducted a comparative effectiveness study using target trial emulation. " * 4]

    assert ingest._space_starved(starved) is True
    assert ingest._space_starved(spaced) is False
    assert ingest._space_starved([""]) is False  # empty is not "starved"

    seen = {}

    def fake_plumber(path, **kwargs):
        seen.update(kwargs)
        return spaced if kwargs.get("x_tolerance") else starved

    monkeypatch.setattr(ingest, "_pypdf_pages", lambda p: starved)
    monkeypatch.setattr(ingest, "_pdfplumber_pages", fake_plumber)
    pages, engine = ingest._extract_pdf(Path("glyph-positioned.pdf"))
    assert pages == spaced
    assert engine == ingest._REPAIR_ENGINE
    assert seen == ingest._REPAIR_KWARGS

    # a well-spaced primary extraction is never re-extracted
    seen.clear()
    monkeypatch.setattr(ingest, "_pypdf_pages", lambda p: spaced)
    pages, engine = ingest._extract_pdf(Path("well-formed.pdf"))
    assert (pages, engine) == (spaced, "pypdf")
    assert seen == {}


def test_bundle_reports_the_engine_that_read_the_main_text():
    """A bundled parse must not relabel its extractor: the stamp is provenance,
    and a supplement merge previously reset it to the module default."""
    sm = parse_text(FAKE_PAPER, manuscript_id="m")
    sm.extractor_version = "target-mcp-ingest/9.9.9 (some-engine)"
    bundled = build_bundle(sm, [("s.pdf", "eTable 1. Codes", 2)], "user_provided")
    assert bundled.extractor_version == "target-mcp-ingest/9.9.9 (some-engine)"


def test_out_of_order_layout_still_fully_assessed():
    # Methods printed AFTER Discussion (accepted-manuscript proof): the sectioner
    # drops the out-of-order Methods heading, but a substantial body still unlocks
    # the full checklist rather than excluding 36 leaves.
    body = ("Discussion\n" + "We interpret the findings in context. " * 300
            + "\nMethods\n" + "Eligibility required age over 40 and a diagnosis. " * 40)
    sm = parse_text("Title line\nAbstract\nWe emulated a target trial.\n" + body,
                    manuscript_id="ooo")
    request = build_judge_request(sm)
    assert len(request["leaf_ids"]) == 39 and request["excluded_leaves"] == []


def test_unresolved_quote_carries_actionable_reason():
    sm = parse_text(FAKE_PAPER, manuscript_id="ur")
    request = build_judge_request(sm)
    verds = _full_verdicts(request, sm)
    for v in verds:
        if v["id"] == "6a":
            v["verdict"] = "reported"
            v["evidence_quotes"] = ["this exact phrase appears nowhere in the manuscript"]
    res = finalize_assessment(sm, verds, request, mode="judge")
    ev = next(i for i in res["items"] if i["id"] == "6a")["evidence"][0]
    assert ev["resolved"] is False
    assert ev.get("reason")  # opaque None replaced by an actionable explanation
    assert "6a" in res["unresolved_evidence_leaves"]


def test_provenance_stamp_binds_to_inputs():
    from target_mcp.render import provenance, render_checklist
    sm = parse_text(FAKE_PAPER, manuscript_id="prov")
    request = build_judge_request(sm)
    res = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    p = provenance(res)
    assert p["stamp"].startswith("TGT-") and len(p["stamp"]) == 16
    assert p["text_sha256"] == res["text_sha256"]
    # stamp changes if the ingested text changes (different manuscript => different sha)
    sm2 = parse_text(FAKE_PAPER + "\nExtra sentence.", manuscript_id="prov2")
    r2 = build_judge_request(sm2)
    res2 = finalize_assessment(sm2, _full_verdicts(r2, sm2), r2, mode="judge")
    assert provenance(res2)["stamp"] != p["stamp"]
    # the render carries the stamp in its footer and structured block
    report = render_checklist(res)
    assert report["provenance"]["stamp"] == p["stamp"]
    assert p["stamp"] in report["markdown"]


def test_render_html_is_self_contained_and_stamped():
    from target_mcp.render import render_checklist
    from target_mcp.render_html import render_html
    sm = parse_text(FAKE_PAPER, manuscript_id="html-1")
    request = build_judge_request(sm)
    res = finalize_assessment(sm, _full_verdicts(request, sm), request, mode="judge")
    html = render_html(render_checklist(res))
    assert html.startswith("<!doctype html>")
    assert "<style>" in html and "http://" not in html and "https://" not in html  # no external assets
    assert "(TARGET) Checklist" in html
    assert "Black Swan Causal Labs — Completeness Assessment" in html
    # all 39 leaf ids present; provenance stamp embedded
    for lid in ("1a", "6d", "7g.i", "21"):
        assert f'class="col-id">{lid}<' in html
    assert render_checklist(res)["provenance"]["stamp"] in html
    assert 'name="target-mcp:stamp"' in html


def test_protocol_table_detected_from_delimited_header():
    from target_mcp.ingest import _detect_protocol_table
    # pipe- or tab-delimited protocol table (the text-path form) with no literal
    # word "table" is still detected via the column-header fallback
    piped = "Component | Hypothetical target trial | Emulation using cohort data"
    tabbed = "Protocol component\tTarget trial\tEmulated trial"
    assert _detect_protocol_table(piped)
    assert _detect_protocol_table(tabbed)
    # prose mentioning both terms (no column separator) does not false-positive
    assert not _detect_protocol_table(
        "We emulated a hypothetical target trial using observational data.")


def test_prompt_hash_stable():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-1")
    r1 = build_judge_request(sm)
    r2 = build_judge_request(sm)
    assert r1["prompt_hash"] == r2["prompt_hash"]
    assert r1["prompt_hash"].startswith("sha256:")


def test_citation_from_jats_builds_apa():
    from target_mcp.retrieve import citation_from_jats
    xml = b"""<article>
      <front>
        <journal-meta><journal-title-group>
          <journal-title>New England Journal of Medicine</journal-title>
        </journal-title-group></journal-meta>
        <article-meta>
          <article-id pub-id-type="doi">10.1056/NEJMoa2115463</article-id>
          <title-group><article-title>Comparative Effectiveness of BNT162b2 and mRNA-1273 Vaccines.</article-title></title-group>
          <contrib-group>
            <contrib contrib-type="author"><name><surname>Dickerman</surname><given-names>Barbra A.</given-names></name></contrib>
            <contrib contrib-type="author"><name><surname>Gerlovin</surname><given-names>Hanna</given-names></name></contrib>
            <contrib contrib-type="author"><name><surname>Madenci</surname><given-names>Arin L.</given-names></name></contrib>
          </contrib-group>
          <pub-date pub-type="ppub"><year>2022</year></pub-date>
          <volume>386</volume><issue>2</issue>
          <fpage>105</fpage><lpage>115</lpage>
        </article-meta>
      </front>
      <body/>
    </article>"""
    cite = citation_from_jats(xml)
    assert cite == ("Dickerman, B. A., Gerlovin, H., & Madenci, A. L. (2022). "
                    "Comparative Effectiveness of BNT162b2 and mRNA-1273 Vaccines. "
                    "New England Journal of Medicine, 386(2), 105–115. "
                    "https://doi.org/10.1056/NEJMoa2115463")
    # best-effort: garbage in, empty string out (never raises)
    assert citation_from_jats(b"<not-jats/>") == ""
    assert citation_from_jats(b"broken <<<") == ""


# --- unheaded introduction (journals that print no "Introduction" heading) ---

_BJA_STYLE = """Abstract
Background: Virtual care is increasingly used for preoperative assessment.
Methods: We conducted a retrospective observational study using a target trial
emulation framework.
Conclusions: The study was inconclusive with respect to major morbidity.
Keywords : causal inference; epidemiology; preoperative assessment
Received: 26 January 2026; Accepted: 30 June 2026
© 2026 The Authors. Published by Elsevier Ltd on behalf of the journal. This is
an open access article under the CC BY license.
doi: 10.1016/j.example.2026.06.012
Editor's key points
• Virtual consultations became common during the pandemic and studies
comparing outcomes were lacking.
• Readers should be cautious in drawing causal inferences from these studies.
Perioperative care has widespread impacts on the millions of patients who
undergo surgery annually, their families, and the health care system. More than
20% of surgical patients experience complications or impaired recovery, and the
perioperative period can be stressful for families because of healthcare visits,
testing, and coordination of postoperative care. Therefore, strategies that
mitigate these burdens are a research priority, and we conducted an
observational comparative effectiveness study using the target trial emulation
framework to address it. Surgery also consumes substantial healthcare resources,
with costs exceeding $US 25 000 per case and complications contributing an
additional $US 20 000 or more per patient episode. Environmentally, surgical care
contributes markedly to carbon emissions, and this impact excludes emissions from
transportation to and from preoperative appointments. Optimising preoperative
assessment was identified through patient and public partnership as a top ten
priority in perioperative research, and the variable uptake of virtual care
created a natural experiment that can be leveraged to evaluate virtual versus
in-person consultations. Our objectives were to estimate clinical noninferiority
and to estimate potential population-level reductions in carbon emissions.
Methods
We emulated a target trial of virtual versus in-person consultation.
Results
Ninety-day morbidity did not differ between groups.
Discussion
The study was inconclusive about noninferiority.
"""


def test_unheaded_introduction_is_split_from_abstract():
    sm = parse_text(_BJA_STYLE, manuscript_id="bja-style")
    names = [s.name for s in sm.sections]
    assert "introduction" in names, "unheaded introduction should be recovered"
    assert names.index("abstract") < names.index("introduction") < names.index("methods")

    intro = next(s for s in sm.sections if s.name == "introduction")
    # The introduction begins at its real first sentence — not mid-licence and
    # not at the key-points box, which stays with the abstract.
    assert sm.full_text[intro.start:].startswith("Perioperative care has widespread")
    assert "Editor's key points" not in sm.full_text[intro.start:intro.end]
    assert "CC BY license" not in sm.full_text[intro.start:intro.end]
    # It carries no heading, because the paper prints none: reporting one would
    # misstate where the content lives.
    assert intro.heading == ""

    # The abstract keeps its own heading and its front matter.
    abstract = next(s for s in sm.sections if s.name == "abstract")
    assert abstract.heading == "Abstract"
    assert "Keywords" in sm.full_text[abstract.start:abstract.end]


def test_explicit_introduction_heading_is_left_alone():
    sm = parse_text(FAKE_PAPER, manuscript_id="fake-2")
    intro = next(s for s in sm.sections if s.name == "introduction")
    assert intro.heading != "", "a real heading must be preserved, not blanked"


def test_no_split_without_a_confident_boundary():
    # Abstract terminators present but nothing that reads as a paragraph start:
    # the map is left exactly as it was rather than guessed at.
    text = "Abstract\nA short abstract.\nKeywords : one; two\nMethods\nWe did things.\n"
    sm = parse_text(text, manuscript_id="stub")
    assert "introduction" not in [s.name for s in sm.sections]


# --- headings whose leading capital was stranded by PDF glyph positioning ---

_SPLIT_HEADING_PAPER = """Abstract
We emulated a target trial of vaccination versus no vaccination.
Introduction
Reinfection after vaccination remains poorly characterised in this population,
and no prior study has emulated a target trial to address it.
Methods
We used a nationwide claims database and defined time zero at the index date.
R esults
Among 12 000 patients, reinfection risk was 5.2% versus 7.9%.
Discussion
Bivalent vaccination meaningfully reduced reinfection risk.
"""


def test_heading_with_stranded_capital_is_detected():
    sm = parse_text(_SPLIT_HEADING_PAPER, manuscript_id="split-heading")
    names = [s.name for s in sm.sections]
    assert "results" in names, "'R esults' is an extraction artifact, not a missing section"
    assert "Sections not detected" not in " ".join(sm.warnings)
    # Methods must stop where Results begins rather than swallowing it.
    methods = next(s for s in sm.sections if s.name == "methods")
    assert "reinfection risk was 5.2%" not in sm.full_text[methods.start:methods.end]
    # The recorded heading is the repaired form: the page prints "Results",
    # the stray space is ours.
    results = next(s for s in sm.sections if s.name == "results")
    assert results.heading == "Results"


def test_repair_does_not_invent_headings():
    # A stranded letter that does not resolve to the closed vocabulary must not
    # become a section boundary.
    text = ("Abstract\nShort abstract.\nMethods\nWe did things.\n"
            "R andomisation\nNot a canonical section heading.\n"
            "Results\nNumbers here.\n")
    sm = parse_text(text, manuscript_id="no-invent")
    assert [s.name for s in sm.sections].count("results") == 1
    assert all(s.heading != "Randomisation" for s in sm.sections)


_DROPCAP_PAPER = """Abstract
Background: We studied fibroid surgery and cardiovascular disease.
Conclusions: Myomectomy was not strongly associated with atherosclerotic CVD.
Key Words: uterine fibroids, target trial emulation, cardiovascular disease
U
terine fibroids are common benign gynecologic tumors affecting over 26 million
reproductive-aged individuals in the United States. Atherosclerotic disease is
the leading cause of death among women, and fibroids have been associated with
higher risk even after controlling for conventional risk factors. Proposed
mechanisms include smooth muscle cell proliferation and hormonal alterations
that may accelerate atherosclerosis through systemic inflammation. Whether
surgical removal alters that risk has not been established, and we therefore
emulated a target trial to estimate it in a nationwide claims cohort of
reproductive-aged individuals with newly diagnosed uterine fibroids. Prior
observational analyses have compared surgical and expectant management without
aligning eligibility, treatment assignment, and the start of follow-up, leaving
them open to immortal time bias and to confounding by indication that varies
with age and comorbidity burden. Emulating a target trial makes those choices
explicit and lets the analysis address the question a randomised trial would
have answered, which is what we set out to do here for myomectomy and for
hysterectomy without oophorectomy, estimating five-year risk in each arm.
MATERIALS AND METHODS
We used deidentified claims data and defined time zero at diagnosis.
RESULTS
Myomectomy was not strongly associated with the outcome.
DISCUSSION
These associations warrant further investigation.
"""


def test_dropcap_marks_the_start_of_an_unheaded_introduction():
    # Elsevier sets the first letter of a section large; it extracts alone on
    # its own line ("U" / "terine fibroids are..."). Without recognising that,
    # the cut lands a paragraph or two late and introduction prose is reported
    # as abstract.
    sm = parse_text(_DROPCAP_PAPER, manuscript_id="dropcap")
    intro = next(s for s in sm.sections if s.name == "introduction")
    assert sm.full_text[intro.start:].startswith("U\nterine fibroids are common")
    abstract = next(s for s in sm.sections if s.name == "abstract")
    assert "terine fibroids are common" not in sm.full_text[abstract.start:abstract.end]


def test_lone_capital_is_not_a_dropcap_when_followed_by_a_capital():
    # An initial in an author line ("J\nDiTosto") must not be read as a drop cap.
    text = ("Abstract\nShort abstract text goes here.\nKeywords: one; two\n"
            "J\nDiTosto and colleagues previously reported this.\n"
            "Methods\nWe did things.\n")
    sm = parse_text(text, manuscript_id="not-a-dropcap")
    assert "introduction" not in [s.name for s in sm.sections]


def test_long_abstract_without_introduction_warns():
    # A lay-summary box between abstract and an unheaded introduction is prose,
    # structurally indistinguishable from introduction prose, so the split
    # declines. It must not do so silently.
    body = ("Abstract\n" + "This is abstract prose about the study. " * 60 + "\n"
            + "Lay summary\n" + "Plain language text for patients. " * 60 + "\n"
            + "Methods\nWe emulated a target trial.\nResults\nNumbers.\n"
              "Discussion\nInterpretation.\n")
    sm = parse_text(body, manuscript_id="lay-summary")
    assert "introduction" not in [s.name for s in sm.sections]
    assert any("may have swallowed an unheaded introduction" in w for w in sm.warnings)


def test_normal_abstract_does_not_warn():
    sm = parse_text(FAKE_PAPER, manuscript_id="normal")
    assert not any("swallowed" in w for w in sm.warnings)


def test_section_hint_adds_a_section_without_touching_the_text():
    body = ("Abstract\n" + "This is abstract prose about the study. " * 60 + "\n"
            + "Lay summary\n" + "Plain language text for patients. " * 60 + "\n"
            + "Methods\nWe emulated a target trial.\nResults\nNumbers.\n"
              "Discussion\nInterpretation.\n")
    plain = parse_text(body, manuscript_id="hint-a")
    offset = plain.full_text.index("Plain language text")
    hinted = parse_text(body, manuscript_id="hint-a", section_hints={"introduction": offset})

    assert hinted.text_sha256 == plain.text_sha256, "a hint must not alter the document"
    intro = next(s for s in hinted.sections if s.name == "introduction")
    assert intro.start == offset
    assert intro.heading == "", "the paper prints no heading; the map must not claim one"
    # the host section is truncated, not duplicated
    abstract = next(s for s in hinted.sections if s.name == "abstract")
    assert abstract.end == offset
    assert not any("swallowed an unheaded introduction" in w for w in hinted.warnings)


def test_bad_section_hints_raise_rather_than_pass_silently():
    sm_text = FAKE_PAPER
    with pytest.raises(ValueError, match="Unknown section"):
        parse_text(sm_text, section_hints={"prologue": 10})
    with pytest.raises(ValueError, match="outside the text"):
        parse_text(sm_text, section_hints={"introduction": 10**9})
    with pytest.raises(ValueError, match="already detected"):
        # FAKE_PAPER has a real Introduction heading
        parse_text(sm_text, section_hints={"introduction": 50})
