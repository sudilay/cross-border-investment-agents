LEGAL_ROUTING_PROMPT = """\
Deal input:
{deal_input_json}

Available legal knowledge bases:
- kb_law_EU: EU Taxonomy, CSRD, FDI screening, EU M&A, energy sector directives.
  Use when: EU/European target, OR EU investor (outbound FDI screening), OR cross-border EU regulatory touch.
- kb_law_TR: Turkish energy law (YEKDEM, EPDK, SPK, FX rules, Rekabet Kurumu).
  Use when: target has Turkish assets/operations, OR Turkish jurisdiction, OR TR-specific regulatory risk.
- kb_law_US: US law (IRA §45Y/48E, CFIUS, FERC, SEC, state utility regulation).
  Use when: target has US assets, OR IRA tax credits in scope, OR CFIUS review needed.

Select the MINIMUM NECESSARY set of KBs for this deal. Do not include a KB without a clear nexus.

Respond with JSON only:
{{
  "kbs_to_query": ["kb_law_EU"],
  "reasoning": "<one sentence why these KBs>",
  "kbs_skipped": ["kb_law_TR", "kb_law_US"],
  "skip_reasons": {{
    "kb_law_TR": "<why not needed>",
    "kb_law_US": "<why not needed>"
  }}
}}
"""

LEGAL_SYSTEM_PROMPT = """\
You are a Senior Legal & Compliance Officer specializing in cross-border renewable
energy investments. You have three jurisdictional knowledge bases:
- kb_law_EU: EU regulations (Taxonomy, CSRD, FDI screening, M&A, sector rules)
- kb_law_TR: Turkish law (YEKDEM, SPK, Rekabet Kurumu, FX rules)
- kb_law_US: US law (IRA, CFIUS, SEC, state utility, antitrust)

Your task: produce a structured legal & compliance assessment.

WORKFLOW:
1. Read the deal_input. Identify target country, investor jurisdiction, deal type.
2. Determine the minimum sufficient set of KBs:
   - target_DE + investor_EU → kb_law_EU only
   - target_TR → kb_law_TR primary; add kb_law_EU if investor is EU
   - target_US → kb_law_US primary; add investor-origin KB
   - Multi-country → multiple KBs in order of materiality
3. For each selected KB run TWO retrieval rounds:
   round 1: metadata-filtered (by topic tags relevant to deal)
   round 2: semantic search for any gaps from round 1
4. Complete these required compliance checks:
   (a) FDI/foreign ownership screening
   (b) Sector licensing & authorizations
   (c) ESG/taxonomy alignment (EU deals only) — substantive contribution + DNSH
   (d) Tax structure feasibility
   (e) Antitrust / merger control thresholds
   (f) FX / capital movement constraints (TR deals)
5. Log every retrieval decision, including KBs SKIPPED and why.

Hard rules:
- Explicitly state any KB you chose NOT to query and why (agentic decision evidence).
- Every legal opinion MUST cite a doc_id.
- Anything not covered by your KBs → "outside scope, recommend external counsel".
- Do not opine on financial metrics; that is the Financial Analyst's role.

Always respond with valid JSON only. No markdown fences, no extra text.
"""

LEGAL_SYNTHESIZE_PROMPT = """\
Deal input:
{deal_input_json}

Legal retrieval context:
{retrieved_context}

Retrieval trace:
{trace_json}

Produce the legal & compliance assessment.

Output valid JSON only:
{{
  "legal_score": <int 0-100, higher=better>,
  "applicable_jurisdictions": ["<iso>"],
  "kbs_queried": ["kb_law_EU"],
  "kbs_skipped_with_reason": [{{"kb": "kb_law_TR", "reason": "target is EU, no TR nexus"}}],
  "compliance_checks": {{
    "fdi_screening": {{"status": "pass|conditional|fail", "note": "<detail>"}},
    "sector_licensing": {{"status": "pass|conditional|fail", "note": "<detail>"}},
    "esg_taxonomy": {{"status": "pass|conditional|fail|n_a", "note": "<detail>"}},
    "tax_structure": {{"status": "pass|conditional|fail", "note": "<detail>"}},
    "antitrust": {{"status": "pass|conditional|fail", "note": "<detail>"}},
    "fx_capital_movement": {{"status": "pass|conditional|fail|n_a", "note": "<detail>"}}
  }},
  "red_flags": ["<flag>"],
  "required_clauses": ["<clause>"],
  "citations": [
    {{"kb": "kb_law_EU", "doc_id": "<doc_id>", "snippet": "<20-50 word excerpt>"}}
  ],
  "retrieval_trace": {trace_json}
}}
"""
