"""
Anchor — requirements synthesis for consulting Business Analysts.

A runnable Streamlit app. It:
  1. Takes stakeholder interview transcripts (sample set, or your own uploads)
  2. Asks a model to extract requirements WITH the exact source quote for each
  3. Verifies every quote against the real transcript IN PLAIN PYTHON (the trust guarantee)
  4. Shows four review lanes: Confirmed / Needs review / Conflicts / Possible gaps
  5. Lets you click any requirement to jump to its source, then export a grounded doc

The one idea that matters: grounding is verified by CODE, not by trusting the model.
If a cited quote isn't actually in the transcript, the requirement is quarantined —
never shown as confirmed. That is the whole product.

Run it:
    pip install -r requirements.txt
    # put your key in .streamlit/secrets.toml  ->  ANTHROPIC_API_KEY = "sk-ant-..."
    streamlit run app.py
"""

import os
import re
import json
import streamlit as st

# ------------------------------------------------------------------ #
#  MODEL SETUP                                                         #
# ------------------------------------------------------------------ #
MODEL = "claude-sonnet-5"  # fast + strong at extraction. Swap to "claude-opus-4-8" for max quality.

def get_client():
    """Return an Anthropic client, or None if no key / SDK is available."""
    key = st.secrets.get("ANTHROPIC_API_KEY", os.environ.get("ANTHROPIC_API_KEY"))
    if not key:
        return None
    try:
        import anthropic
        return anthropic.Anthropic(api_key=key)
    except Exception:
        return None


# ------------------------------------------------------------------ #
#  SAMPLE SOURCES (so the app demos with zero setup)                  #
#  E-commerce firm "losing orders". Seeded with a contradiction,      #
#  a vague ungroundable statement, multi-source consensus, filler.    #
# ------------------------------------------------------------------ #
SAMPLE_SOURCES = [
    {
        "id": "S1", "name": "Priya Menon", "role": "Warehouse Operations Manager",
        "segments": [
            ("S1-01", "Priya", "Thanks for making time. Happy to walk you through where things break for us."),
            ("S1-02", "Priya", "The biggest thing is when an order comes in and the line-item totals don't reconcile with what's in the system. Right now we just kind of email finance and hope someone catches it before it ships."),
            ("S1-03", "Priya", "Honestly the whole returns process is a mess. It feels chaotic and I don't even know where to start with it."),
            ("S1-04", "Priya", "If an order sits unfulfilled for more than 48 hours, we should just auto-cancel it and release the inventory. Holding them open clogs everything up."),
            ("S1-05", "Priya", "We need the inventory count to sync with the warehouse system in near real time. Right now there's a lag and we end up overselling stock we don't have."),
            ("S1-06", "Priya", "Anyway, do you want a coffee? The machine here is surprisingly good."),
            ("S1-07", "Priya", "Oh, and when something is out of stock, the system should stop it from even being added to a cart. That would save us so many angry calls."),
        ],
    },
    {
        "id": "S2", "name": "Marcus Bell", "role": "Customer Support Lead",
        "segments": [
            ("S2-01", "Marcus", "Good to meet you. I've got a list a mile long but I'll try to keep it to the big ones."),
            ("S2-02", "Marcus", "The number one complaint is customers not getting any notification when their order is delayed. We need automated status updates at each step of fulfilment."),
            ("S2-03", "Marcus", "Whatever you do, please do not auto-cancel orders. Customers hate it. Even if an order is unfulfilled for a while, it should go to a manual review queue and never be cancelled automatically."),
            ("S2-04", "Marcus", "I also need to see the full history of an order in one place when a customer calls. Right now I'm clicking through five different screens to piece it together."),
            ("S2-05", "Marcus", "Sometimes the address validation fails silently and the package just goes to the wrong place. Then it's a whole thing to recover it."),
        ],
    },
    {
        "id": "S3", "name": "Dana Okafor", "role": "Finance Analyst",
        "segments": [
            ("S3-01", "Dana", "From finance's side, any order flagged for a total mismatch needs to lock until we review it. It absolutely should not ship in that state."),
            ("S3-02", "Dana", "We'd also want a reconciliation report generated automatically at the end of every month, rather than someone building it by hand."),
        ],
    },
]

# Cached fallback used only if the live model is unavailable, so the app always demos.
# Every quote below is copied verbatim from the segments above, so grounding verifies for real.
SAMPLE_RESULT = {
    "requirements": [
        {"statement": "The system shall flag orders where line-item totals do not reconcile and lock them from shipping until reviewed.",
         "category": "Order Integrity", "type": "functional", "confidence": "high",
         "evidence": [{"segment_id": "S1-02", "verbatim_quote": "the line-item totals don't reconcile with what's in the system"},
                      {"segment_id": "S3-01", "verbatim_quote": "any order flagged for a total mismatch needs to lock until we review it"}]},
        {"statement": "Inventory counts shall sync with the warehouse system in near real time to prevent overselling.",
         "category": "Inventory", "type": "functional", "confidence": "high",
         "evidence": [{"segment_id": "S1-05", "verbatim_quote": "sync with the warehouse system in near real time"}]},
        {"statement": "Out-of-stock items shall be prevented from being added to a cart.",
         "category": "Inventory", "type": "functional", "confidence": "high",
         "evidence": [{"segment_id": "S1-07", "verbatim_quote": "the system should stop it from even being added to a cart"}]},
        {"statement": "Customers shall receive automated status notifications at each step of order fulfilment.",
         "category": "Customer Communication", "type": "functional", "confidence": "high",
         "evidence": [{"segment_id": "S2-02", "verbatim_quote": "automated status updates at each step of fulfilment"}]},
        {"statement": "Support staff shall be able to view the full history of an order in a single unified view.",
         "category": "Support Tooling", "type": "functional", "confidence": "high",
         "evidence": [{"segment_id": "S2-04", "verbatim_quote": "see the full history of an order in one place"}]},
        {"statement": "The system shall generate a reconciliation report automatically at the end of every month.",
         "category": "Finance", "type": "functional", "confidence": "medium",
         "evidence": [{"segment_id": "S3-02", "verbatim_quote": "reconciliation report generated automatically at the end of every month"}]},
        {"statement": "Unfulfilled orders older than 48 hours shall be auto-cancelled and their inventory released.",
         "category": "Order Lifecycle", "type": "business-rule", "confidence": "high",
         "evidence": [{"segment_id": "S1-04", "verbatim_quote": "auto-cancel it and release the inventory"}]},
        {"statement": "Unfulfilled orders shall never be auto-cancelled; they shall route to a manual review queue instead.",
         "category": "Order Lifecycle", "type": "business-rule", "confidence": "high",
         "evidence": [{"segment_id": "S2-03", "verbatim_quote": "it should go to a manual review queue and never be cancelled automatically"}]},
    ],
    "ungrounded_candidates": [
        {"statement": "The returns process may need to be redesigned.",
         "reasoning": "Speaker signals frustration ('the whole returns process is a mess') but states no concrete requirement. Surfaced for the analyst to probe, not asserted."}
    ],
    "conflicts": [
        {"note": "Warehouse wants unfulfilled orders auto-cancelled after 48h; Support wants them never auto-cancelled. Direct conflict on the same lifecycle rule.",
         "side_a": {"statement": "Auto-cancel unfulfilled orders after 48 hours", "segment_id": "S1-04", "verbatim_quote": "auto-cancel it and release the inventory"},
         "side_b": {"statement": "Never auto-cancel; route to manual review", "segment_id": "S2-03", "verbatim_quote": "never be cancelled automatically"}}
    ],
}


# ------------------------------------------------------------------ #
#  DETERMINISTIC LAYER  (plain Python — the trust guarantee)          #
# ------------------------------------------------------------------ #
def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())).strip()


def build_seg_map(sources):
    m = {}
    for src in sources:
        for sid, speaker, text in src["segments"]:
            m[sid] = {"id": sid, "speaker": speaker, "text": text,
                      "source_id": src["id"], "source_name": src["name"]}
    return m


def verify_evidence(ev, seg_map):
    """The refusal mechanism: does the cited quote actually exist in the cited segment?
    Runs in code. Never trusts the model's word."""
    seg = seg_map.get(ev.get("segment_id"))
    if not seg:
        return {**ev, "verified": False, "reason": "segment_missing"}
    ok = norm(ev.get("verbatim_quote", "")) in norm(seg["text"])
    return {**ev, "verified": ok, "reason": "ok" if ok else "quote_not_found",
            "source_id": seg["source_id"], "source_name": seg["source_name"]}


def process_result(raw, seg_map):
    reqs = []
    for i, r in enumerate(raw.get("requirements", [])):
        evidence = [verify_evidence(e, seg_map) for e in r.get("evidence", [])]
        grounded = any(e["verified"] for e in evidence)
        reqs.append({**r, "id": f"R{i+1}", "evidence": evidence,
                     "grounding": "grounded" if grounded else "quarantined"})

    confirmed = [r for r in reqs if r["grounding"] == "grounded"]
    quarantined = [r for r in reqs if r["grounding"] == "quarantined"]
    fabrication_attempts = sum(1 for r in reqs for e in r["evidence"] if not e["verified"])

    consumed = {e["segment_id"] for r in confirmed for e in r["evidence"] if e["verified"]}
    substantive = lambda t: len(t.split()) >= 12
    all_segs = list(seg_map.values())
    subs = [s for s in all_segs if substantive(s["text"])]
    gaps = [s for s in subs if s["id"] not in consumed]
    coverage = round(100 * len(consumed) / max(len(subs), 1))

    conflicts = []
    for i, c in enumerate(raw.get("conflicts", [])):
        a = verify_evidence({"segment_id": c["side_a"]["segment_id"], "verbatim_quote": c["side_a"]["verbatim_quote"]}, seg_map)
        b = verify_evidence({"segment_id": c["side_b"]["segment_id"], "verbatim_quote": c["side_b"]["verbatim_quote"]}, seg_map)
        conflicts.append({"id": f"C{i+1}", "note": c.get("note", ""),
                          "a_statement": c["side_a"].get("statement", ""), "side_a": a,
                          "b_statement": c["side_b"].get("statement", ""), "side_b": b})

    return {"confirmed": confirmed, "quarantined": quarantined,
            "ungrounded": raw.get("ungrounded_candidates", []),
            "conflicts": conflicts, "gaps": gaps,
            "coverage": coverage, "fabrication_attempts": fabrication_attempts}


# ------------------------------------------------------------------ #
#  UPLOAD PARSING  (turn a file into segments)                        #
# ------------------------------------------------------------------ #
def parse_upload(file, src_index):
    """Split an uploaded transcript/doc into segments with stable IDs.
    Handles .txt / .vtt / .docx. Anchor begins at the transcript; audio is
    transcribed upstream by the firm's approved tools."""
    name = file.name
    ext = name.lower().rsplit(".", 1)[-1]
    text = ""
    if ext == "docx":
        try:
            import docx
            text = "\n".join(p.text for p in docx.Document(file).paragraphs)
        except Exception:
            text = ""
    else:  # txt, vtt, md
        raw = file.read().decode("utf-8", errors="ignore")
        if ext == "vtt":
            # keep only caption text lines (skip timestamps / WEBVTT header)
            lines = [ln for ln in raw.splitlines()
                     if ln.strip() and "-->" not in ln and not ln.strip().isdigit()
                     and ln.strip().upper() != "WEBVTT"]
            text = "\n".join(lines)
        else:
            text = raw

    sid_prefix = f"S{src_index}"
    segments = []
    for i, line in enumerate([l for l in text.split("\n") if l.strip()], start=1):
        line = line.strip()
        m = re.match(r"^([A-Z][\w .'-]{0,30}):\s*(.+)$", line)
        speaker, body = (m.group(1), m.group(2)) if m else ("", line)
        segments.append((f"{sid_prefix}-{i:02d}", speaker, body))
    return {"id": sid_prefix, "name": name, "role": "Uploaded source", "segments": segments}


# ------------------------------------------------------------------ #
#  LLM LAYER                                                          #
# ------------------------------------------------------------------ #
def build_prompt(sources):
    block = "\n\n".join(
        f"SOURCE {s['id']} — {s['name']}, {s['role']}\n" +
        "\n".join(f"[{sid}] {sp}: {tx}" for sid, sp, tx in s["segments"])
        for s in sources
    )
    return f"""You extract requirements from consulting stakeholder interviews.

You are given interview segments. Each segment has an ID in square brackets.

RULES — follow exactly:
1. Every requirement MUST include a "verbatim_quote" copied word-for-word from the text of ONE segment, plus that segment's ID. Do NOT paraphrase the quote. Do NOT invent a source.
2. If a need is only implied but never concretely stated, do NOT output it as a requirement. Put it under "ungrounded_candidates" with your reasoning instead.
3. Flag any pair of requirements that directly conflict under "conflicts", citing both sides with verbatim quotes.
4. Ignore greetings, small talk, and tangents.

Return ONLY valid JSON, no prose, no markdown fences, in exactly this shape:
{{
  "requirements": [
    {{ "statement": "...", "category": "...", "type": "functional|non-functional|constraint|business-rule",
       "confidence": "high|medium|low",
       "evidence": [ {{ "segment_id": "S1-02", "verbatim_quote": "exact words from that segment" }} ] }}
  ],
  "ungrounded_candidates": [ {{ "statement": "...", "reasoning": "..." }} ],
  "conflicts": [ {{ "note": "...",
      "side_a": {{ "statement": "...", "segment_id": "...", "verbatim_quote": "..." }},
      "side_b": {{ "statement": "...", "segment_id": "...", "verbatim_quote": "..." }} }} ]
}}

SEGMENTS:
{block}"""


def run_extraction(client, sources):
    msg = client.messages.create(
        model=MODEL, max_tokens=4000,
        messages=[{"role": "user", "content": build_prompt(sources)}],
    )
    text = "".join(getattr(b, "text", "") for b in msg.content)
    text = text.replace("```json", "").replace("```", "").strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


# ------------------------------------------------------------------ #
#  EXPORT                                                             #
# ------------------------------------------------------------------ #
def build_markdown(result, decisions):
    kept = [r for r in result["confirmed"] if decisions.get(r["id"]) != "rejected"]
    out = "# Requirements Map\n\n_Generated by Anchor. Every requirement below is grounded in a verified source quote._\n\n"
    for i, r in enumerate(kept, 1):
        out += f"## R{i}. {r['statement']}\n- **Type:** {r['type']}  ·  **Category:** {r['category']}\n- **Sources:**\n"
        for e in r["evidence"]:
            src = f" ({e.get('source_name')})" if e.get("source_name") else ""
            out += f"  - `{e['segment_id']}`{src}: \"{e['verbatim_quote']}\"\n"
        out += "\n"
    if result["conflicts"]:
        out += "## Open conflicts to resolve\n"
        for c in result["conflicts"]:
            out += f"- {c['a_statement']}  ⚔  {c['b_statement']}  (`{c['side_a']['segment_id']}` vs `{c['side_b']['segment_id']}`)\n"
        out += "\n"
    if result["gaps"]:
        out += "## Possible gaps (source passages with no requirement)\n"
        for g in result["gaps"]:
            out += f"- `{g['id']}`: \"{g['text']}\"\n"
    return out


# ================================================================== #
#  UI                                                                 #
# ================================================================== #
st.set_page_config(page_title="Anchor", page_icon="⚓", layout="wide")

# ---- state ----
ss = st.session_state
ss.setdefault("result", None)
ss.setdefault("sources", None)
ss.setdefault("active_seg", None)
ss.setdefault("decisions", {})
ss.setdefault("used_fallback", False)

# ---- header ----
st.markdown("## ⚓ Anchor")
st.caption("Turn messy stakeholder interviews into a first-pass requirements map — where every requirement "
           "is tied to the exact words that justify it, and nothing ungrounded is ever presented as fact.")

# ---- sidebar: sources + run ----
with st.sidebar:
    st.subheader("Sources for this engagement")
    st.caption("Upload transcripts and documents (.txt, .vtt, .docx). Recordings are transcribed upstream by "
               "your firm's approved tools — Anchor begins at the transcript.")
    mode = st.radio("Input", ["Use sample engagement", "Upload my own files"], label_visibility="collapsed")

    sources = None
    if mode == "Use sample engagement":
        sources = SAMPLE_SOURCES
        for s in SAMPLE_SOURCES:
            st.write(f"📄 **{s['name']}** · {s['role']} · `{s['id']}`")
    else:
        ups = st.file_uploader("Upload transcripts", type=["txt", "vtt", "docx", "md"], accept_multiple_files=True)
        if ups:
            sources = [parse_upload(f, i + 1) for i, f in enumerate(ups)]
            for s in sources:
                st.write(f"📄 **{s['name']}** · {len(s['segments'])} segments · `{s['id']}`")

    client = get_client()
    if client is None:
        st.info("No API key found — the app will run in cached-sample mode. "
                "Add `ANTHROPIC_API_KEY` in secrets to run live extraction.")

    run = st.button("Analyze sources", type="primary", use_container_width=True, disabled=not sources)

if run and sources:
    seg_map = build_seg_map(sources)
    ss.decisions, ss.active_seg = {}, None
    with st.spinner("Segmenting → extracting (AI) → verifying every quote (code) → checking coverage…"):
        if client is not None:
            try:
                raw = run_extraction(client, sources)
                ss.used_fallback = False
            except Exception as e:
                raw, ss.used_fallback = SAMPLE_RESULT, True
        else:
            raw, ss.used_fallback = SAMPLE_RESULT, True
        # If someone uploaded their own files, the cached sample won't map to them.
        if ss.used_fallback and mode == "Upload my own files":
            st.warning("Live model unavailable and cached sample doesn't match uploaded files. "
                       "Add an API key to analyze your own transcripts.")
        ss.sources = sources
        ss.result = process_result(raw, seg_map)

# ---- results ----
if ss.result:
    r = ss.result
    seg_map = build_seg_map(ss.sources)

    if ss.used_fallback:
        st.warning("⚡ Live model unavailable — showing a cached sample analysis so you can still review. "
                   "The deterministic checks below ran for real on this data.")

    c1, c2, c3 = st.columns(3)
    c1.metric("Confirmed requirements", len(r["confirmed"]))
    c2.metric("Source coverage", f"{r['coverage']}%")
    c3.metric("Unverifiable citations caught", r["fabrication_attempts"])

    st.download_button("⬇️ Export requirements map (.md)",
                       data=build_markdown(r, ss.decisions),
                       file_name="requirements_map.md", mime="text/markdown")

    left, right = st.columns([3, 2], gap="large")

    # ---------------- LEFT: review lanes ----------------
    with left:
        t1, t2, t3, t4 = st.tabs([
            f"✅ Confirmed ({len(r['confirmed'])})",
            f"⚠️ Needs review ({len(r['quarantined']) + len(r['ungrounded'])})",
            f"🔀 Conflicts ({len(r['conflicts'])})",
            f"🔍 Possible gaps ({len(r['gaps'])})",
        ])

        with t1:
            st.caption("Grounded requirements. Every one carries a source quote verified by code. "
                       "Accept, reject, or click a quote to see its source.")
            for req in r["confirmed"]:
                with st.container(border=True):
                    st.markdown(f"**{req['statement']}**")
                    tags = f"`{req['type']}` · `{req['category']}`"
                    if len(req["evidence"]) > 1:
                        tags += f" · ✅ {len(req['evidence'])} sources agree"
                    st.caption(tags)
                    for e in req["evidence"]:
                        badge = "🟢 verified" if e["verified"] else "🟠 unverifiable"
                        col_q, col_b = st.columns([5, 1])
                        col_q.markdown(f"> _{e['verbatim_quote']}_  \n<small>{e['segment_id']} · {e.get('source_name','')} · {badge}</small>",
                                       unsafe_allow_html=True)
                        if col_b.button("View", key=f"v_{req['id']}_{e['segment_id']}"):
                            ss.active_seg = e["segment_id"]
                    a, b = st.columns(2)
                    if a.button("Accept", key=f"acc_{req['id']}"):
                        ss.decisions[req["id"]] = "accepted"
                    if b.button("Reject", key=f"rej_{req['id']}"):
                        ss.decisions[req["id"]] = "rejected"
                    if ss.decisions.get(req["id"]):
                        st.caption(f"→ {ss.decisions[req['id']]}")

        with t2:
            st.caption("The tool would not confirm these. It refuses to present anything it can't ground — "
                       "this is the point, not a bug.")
            for req in r["quarantined"]:
                with st.container(border=True):
                    st.markdown(f"🟠 **{req['statement']}**")
                    st.caption("Cited source could not be verified in the transcript — quarantined, not shown as confirmed.")
            for u in r["ungrounded"]:
                with st.container(border=True):
                    st.markdown(u["statement"])
                    st.caption(f"Why not confirmed: {u['reasoning']}")
            if not r["quarantined"] and not r["ungrounded"]:
                st.info("Nothing needed quarantine on this run.")

        with t3:
            st.caption("Two stakeholders asked for opposite things. The tool flags; you decide. It never auto-resolves.")
            for c in r["conflicts"]:
                with st.container(border=True):
                    st.markdown("🔀 **Conflict**")
                    st.caption(c["note"])
                    for side, statement in [(c["side_a"], c["a_statement"]), (c["side_b"], c["b_statement"])]:
                        col_q, col_b = st.columns([5, 1])
                        col_q.markdown(f"**{statement}**  \n> _{side['verbatim_quote']}_  \n<small>{side['segment_id']}</small>",
                                       unsafe_allow_html=True)
                        if col_b.button("View", key=f"cf_{c['id']}_{side['segment_id']}"):
                            ss.active_seg = side["segment_id"]
            if not r["conflicts"]:
                st.info("No contradictions detected.")

        with t4:
            st.caption("Substantive source passages that produced no requirement. A missed requirement is invisible — "
                       "so we surface these for you to check.")
            for g in r["gaps"]:
                col_q, col_b = st.columns([5, 1])
                col_q.markdown(f"> _{g['text']}_  \n<small>{g['id']} · {g['source_name']}</small>", unsafe_allow_html=True)
                if col_b.button("View", key=f"gap_{g['id']}"):
                    ss.active_seg = g["id"]
            if not r["gaps"]:
                st.info("Every substantive passage was covered.")

    # ---------------- RIGHT: source panel ----------------
    with right:
        st.markdown("##### 📄 Source transcript")
        if ss.active_seg:
            st.caption(f"Showing source for **{ss.active_seg}**")
        for src in ss.sources:
            st.markdown(f"**{src['name']}** · {src['role']} · `{src['id']}`")
            for sid, sp, tx in src["segments"]:
                if sid == ss.active_seg:
                    st.markdown(
                        f"<div style='background:#ccfbf1;border:1px solid #14b8a6;border-radius:8px;padding:8px 10px;margin:3px 0'>"
                        f"<small><b>{sid}</b> · {sp}</small><br>{tx}</div>",
                        unsafe_allow_html=True)
                else:
                    st.markdown(f"<div style='padding:6px 10px;margin:2px 0'><small style='color:#94a3b8'>{sid} · {sp}</small><br>"
                                f"<span style='color:#334155'>{tx}</span></div>", unsafe_allow_html=True)
else:
    st.info("Pick a source set in the sidebar and click **Analyze sources** to begin.")
