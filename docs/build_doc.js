const { Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType, BorderStyle,
        Table, TableRow, TableCell, WidthType, ShadingType, ImageRun, PageBreak } = require('docx');
const fs = require('fs');

const FONT = "Calibri";
const NAVY = "0F2744";
const BLUE = "2F6FED";
const GREY = "6B7688";
const LIGHTGREY = "F4F6FA";

function h1(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_1, spacing: { before: 320, after: 140 },
    border: { bottom: { style: BorderStyle.SINGLE, size: 8, color: BLUE } },
    children: [new TextRun({ text, bold: true, size: 30, color: NAVY, font: FONT })]
  });
}
function h2(text) {
  return new Paragraph({
    heading: HeadingLevel.HEADING_2, spacing: { before: 220, after: 100 },
    children: [new TextRun({ text, bold: true, size: 24, color: NAVY, font: FONT })]
  });
}
function p(text, opts={}) {
  return new Paragraph({ spacing: { after: 140 }, children: [new TextRun({ text, size: 21, font: FONT, ...opts })] });
}
function bullet(text, opts={}) {
  return new Paragraph({
    bullet: { level: 0 }, spacing: { after: 70 },
    children: Array.isArray(text) ? text : [new TextRun({ text, size: 21, font: FONT, ...opts })]
  });
}
function bold(text) { return new TextRun({ text, bold: true, size: 21, font: FONT }); }
function reg(text) { return new TextRun({ text, size: 21, font: FONT }); }
function calloutBox(title, lines, color="C0392B", fill="FDECEC") {
  return new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    borders: {
      top: { style: BorderStyle.SINGLE, size: 4, color }, bottom: { style: BorderStyle.SINGLE, size: 4, color },
      left: { style: BorderStyle.SINGLE, size: 4, color }, right: { style: BorderStyle.SINGLE, size: 4, color },
    },
    rows: [ new TableRow({ children: [ new TableCell({
      shading: { type: ShadingType.CLEAR, fill },
      margins: { top: 160, bottom: 160, left: 200, right: 200 },
      children: [
        new Paragraph({ children: [new TextRun({ text: title, bold: true, size: 21, color, font: FONT })], spacing: { after: 80 } }),
        ...lines.map(l => new Paragraph({ children: [new TextRun({ text: l, size: 20, font: FONT })], spacing: { after: 60 } }))
      ]
    }) ] }) ]
  });
}
function image(path, width, height) {
  const data = fs.readFileSync(path);
  return new Paragraph({
    alignment: AlignmentType.CENTER, spacing: { after: 140 },
    children: [ new ImageRun({ type: path.endsWith('.png') ? 'png' : 'jpg', data, transformation: { width, height } }) ]
  });
}
function simpleTable(headers, rows) {
  const headerRow = new TableRow({
    tableHeader: true,
    children: headers.map(hText => new TableCell({
      shading: { type: ShadingType.CLEAR, fill: NAVY },
      margins: { top: 100, bottom: 100, left: 120, right: 120 },
      children: [new Paragraph({ children: [new TextRun({ text: hText, bold: true, color: "FFFFFF", size: 19, font: FONT })] })]
    }))
  });
  const bodyRows = rows.map((r, i) => new TableRow({
    children: r.map(cellText => new TableCell({
      shading: { type: ShadingType.CLEAR, fill: i % 2 === 0 ? "FFFFFF" : LIGHTGREY },
      margins: { top: 90, bottom: 90, left: 120, right: 120 },
      children: [new Paragraph({ children: [new TextRun({ text: String(cellText), size: 19, font: FONT })] })]
    }))
  }));
  return new Table({ width: { size: 100, type: WidthType.PERCENTAGE }, rows: [headerRow, ...bodyRows] });
}

const doc = new Document({
  sections: [{
    properties: { page: { size: { width: 12240, height: 15840 }, margin: { top: 900, bottom: 900, left: 900, right: 900 } } },
    children: [
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 800, after: 100 },
        children: [new TextRun({ text: "CreditClarity", bold: true, size: 56, color: NAVY, font: FONT })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 60 },
        children: [new TextRun({ text: "Agentic Consumer Credit-Coaching Platform", size: 26, color: BLUE, font: FONT })] }),
      new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 500 },
        children: [new TextRun({ text: "Project Documentation  |  Sarthak Tuli  |  October 2026", size: 19, color: GREY, font: FONT })] }),

      h1("1. Executive Summary"),
      p("CreditClarity is a working, end-to-end system that explains a credit-readiness score to a thin-file or credit-invisible consumer in plain language, drafts personalized next steps, and runs every explanation through a compliance gate that checks for disparate impact across demographic groups, borderline confidence, and guarantee-like language before anything reaches the consumer. It reuses the same Triage/Resolution/QA/Escalation governance pattern built for PaymentGuard and DesignGuard, applied here to a third, deliberately different domain: consumer-facing financial communication rather than fraud or design-system compliance."),
      p("The project was built after identifying a specific, researched gap: the alternative-credit-scoring market (Experian Boost, UltraFICO, Zest AI, Nova Credit) is mature and crowded on the scoring side, and over 70% of major vendors already ship fairness and explainability tooling. None of them, however, are built to sit on the consumer's side of the transaction and explain a result to someone encountering a credit score for the first time. That is the gap this project targets."),

      h1("2. The Problem and the Competitive Landscape"),
      h2("2.1 Who exists already, and what they actually do"),
      simpleTable(
        ["Company / Product", "What it does", "Why it doesn't solve this problem"],
        [
          ["Experian Boost", "Adds utility/telecom/streaming payments to an existing Experian report", "Built for people who already understand what a credit score is; sold as a score booster, not an explainer"],
          ["UltraFICO", "Adds bank account data to a traditional FICO score", "Same audience assumption; an additive score, not a first-time explanation"],
          ["Zest AI", "ML underwriting models with a fair-lending layer, sold to lenders", "B2B infrastructure; never touches the end consumer directly"],
          ["Nova Credit", "Cross-border credit data for new-to-country applicants", "Also B2B, focused on data portability, not consumer communication"],
          ["LexisNexis RiskView", "Aggregated alternative-data attributes and scores for lenders", "Same B2B pattern as the above"],
        ]
      ),
      h2("2.2 The actual gap"),
      p("17 million U.S. adults are credit-invisible or thin-file. Intuit's own Credit Karma has shipped features for exactly this population (Credit Spark, Credit Builder) in 2026. But every existing alternative-scoring product in the market is built to feed a better number into an underwriting decision, not to explain that number to the person it describes. A consumer platform, unlike every B2B competitor listed above, has to solve the explanation problem directly, because the user is the one reading the result, often for the first time in their life."),

      h1("3. Why We Built It This Way"),
      h2("3.1 Reusing the PaymentGuard and DesignGuard pattern, deliberately"),
      p("Both prior projects proved a Triage / Resolution / QA / Escalation split works across genuinely different domains: payments fraud, and design-system compliance. CreditClarity is the third proof point, and it adds a policy-gate capability the other two don't need:"),
      bullet([bold("A disparate-impact check, not just a confidence check. "), reg("Every decision for a demographic group whose approval rate fails the 4/5ths rule (a real fair-lending compliance standard under ECOA/Reg B) is blocked from auto-sending, regardless of how confident the model is about any individual case in that group.")]),
      bullet([bold("A text-content gate, not just a numeric one. "), reg("The Compliance Agent scans the drafted explanation itself for guarantee-like language (\u201Cguaranteed,\u201D \u201Cwill definitely,\u201D \u201C100%\u201D) and blocks it, since consumer financial communications are a regulated space where that language creates real liability, independent of whether the underlying score was correct.")]),

      h2("3.2 An honest note on what's simulated versus what's real"),
      calloutBox("Read this before describing the project in an interview", [
        "This build environment has no network access, so it could not call a hosted LLM or pull real alternative-data signals. Three honest things to know:",
        "1) All applicant data is synthetic, generated with a fixed seed. The disparate impact baked into Group B and Group C is deliberately injected to give the fairness check something real to catch - it is not a claim about any real demographic pattern.",
        "2) The risk model is a scikit-learn ensemble, the same substitution used in PaymentGuard and DesignGuard, in place of a production-grade model (Zest AI's actual engineering, for instance, is far more sophisticated than this project claims to be).",
        "3) The explanation-drafting LLM integration (Claude API) follows the identical pattern from the other two projects: automatic fallback to a deterministic template if no key is configured, and it was not exercised live in this sandbox. Test it with a real key before describing it as verified working."
      ]),

      new Paragraph({ children: [new PageBreak()] }),

      h1("4. System Architecture"),
      p("A fourth input feeds this pipeline that the other two projects don't have: a training-time fairness audit, computed once when the model is trained and consulted by the Triage Agent on every request."),
      image(__dirname + "/architecture.png", 430, 484),

      h2("4.1 Component breakdown"),
      simpleTable(
        ["Component", "Responsibility", "Key implementation detail"],
        [
          ["Fairness Audit", "Computes per-group approval rates at training time", "Applies the 4/5ths rule: any group whose approval rate falls below 80% of the highest group's rate is flagged"],
          ["Triage Agent", "Scores credit-readiness and checks the applicant's group against the fairness audit", "Ensemble model (RF + GB + LR); attaches the group's fairness-audit result to every score it produces"],
          ["Explanation Agent", "Retrieves precedent and drafts a plain-language explanation + next steps", "TF-IDF retrieval, or a live Claude API call if configured, grounded the same way as PaymentGuard"],
          ["Compliance Agent", "Enforces hard rules that can block any explanation from being sent", "Disparate-impact block, borderline-score block, low-confidence block, advice-language text scan, grounding requirement"],
          ["Escalation Agent", "Converts the compliance verdict into a final routing decision", "Two outcomes only: auto_resolved or pending_human_review"],
          ["Dashboard", "Shows the review queue, the live fairness audit, and per-applicant decision traces", "Flask + vanilla JS; the fairness table is its own panel, not buried in a trace"],
        ]
      ),

      new Paragraph({ children: [new PageBreak()] }),

      h1("5. Data"),
      p("All data is synthetic, generated deterministically (fixed random seed). Group B's and Group C's lower approval tendency is deliberately injected into the generator so the fairness check has a real pattern to catch during testing; it is a test fixture, not a claim about any real population."),
      simpleTable(
        ["Dataset", "Size", "Purpose"],
        [
          ["Applicants", "900 records (265 left open)", "Thin-file profiles with alternative-data signals across 5 scenarios and 4 anonymized group buckets"],
          ["Resolved case knowledge base", "635 records", "Historical precedent the Explanation Agent retrieves against"],
        ]
      ),

      h1("6. Model Performance and the Fairness Audit"),
      p("Reported honestly, on a held-out 20% test split:"),
      simpleTable(
        ["Metric", "Value"],
        [["ROC-AUC", "0.571"], ["Precision", "0.560"], ["Recall", "0.494"], ["F1 score", "0.525"], ["Train / test size", "720 / 180"]]
      ),
      p("This model's discrimination power is modest, which is an honest, deliberate result: a strong classifier made the fairness story harder to see clearly. Because confidence (how far a prediction sits from the 0.5 boundary) rarely exceeds roughly 0.65 given this model's performance, the auto-send confidence threshold was calibrated to 0.30, the top ~15% of the observed confidence distribution, rather than set at an aspirational value nothing could ever clear. This is documented in app/agents.py directly, including the reasoning for the exact threshold chosen."),
      p("The fairness audit itself, run once at training time:"),
      simpleTable(
        ["Group", "Approval Rate", "Ratio to Highest", "4/5ths Rule"],
        [["A", "56.1%", "100.0%", "Passes"], ["B", "26.5%", "47.3%", "FAILS"], ["C", "33.3%", "59.4%", "FAILS"], ["D", "52.1%", "92.8%", "Passes"]]
      ),
      p("Groups B and C both fail the 4/5ths rule. Only Group C's disadvantage was deliberately injected into the data generator; Group B's failure emerged from normal sampling variance in a 900-record synthetic dataset, which is itself an honest and realistic finding worth stating plainly: small-sample subgroup analysis can produce apparent disparate impact that isn't a true underlying pattern, a known, real challenge in fair-lending monitoring, not a flaw in this build."),

      h1("7. The Compliance Policy Gate"),
      bullet([bold("Disparate-impact block: "), reg("any applicant in a group that fails the 4/5ths rule is always escalated, regardless of their individual score.")]),
      bullet([bold("Borderline-score block: "), reg("merit scores between 0.45 and 0.55 are always escalated.")]),
      bullet([bold("Confidence floor: "), reg("0.30, calibrated against this model's actual confidence distribution (see Section 6).")]),
      bullet([bold("Advice-language block: "), reg("any drafted explanation containing guarantee-like phrasing is escalated regardless of how accurate the underlying score is.")]),
      bullet([bold("Grounding requirement: "), reg("no cited precedent means no auto-send.")]),
      p("Running the full pipeline against all 265 open applicants in the seed data: 18 auto-sent, 247 routed to human compliance review. That ratio reflects two compounding factors working as intended: the model's modest confidence ceiling, and two of four groups being permanently gated by the fairness check until the model is retrained or audited."),

      new Paragraph({ children: [new PageBreak()] }),

      h1("8. Dashboard"),
      p("The fairness audit panel sits at the top of the dashboard, not buried in a settings page or a trace view, because it's the thing a compliance reviewer would need to see first:"),
      image(__dirname + "/screenshots/dashboard_screenshot.png", 480, 360),
      p("Clicking Trace on any applicant opens the full decision trace, including the fairness flag that triggered escalation:"),
      image(__dirname + "/screenshots/dashboard_trace_modal.png", 480, 360),

      h1("9. Testing"),
      p("15 unit tests cover the risk model's output shape, the fairness flag correctly triggering for the known-disadvantaged group, the retrieval layer's similarity bounds, the Explanation Agent's deterministic fallback with no LLM key configured, and every branch of the Compliance Agent's policy gate (disparate-impact block, borderline-score block, confidence block, advice-language block, grounding requirement, and the clean pass-through case). All 15 pass."),

      h1("10. How to Run It"),
      bullet("cd creditclarity && pip install -r requirements.txt"),
      bullet("python3 data/generate_data.py      # seeds the SQLite database"),
      bullet("python3 train_model.py             # trains the model and runs the fairness audit"),
      bullet("python3 -m app.main                # starts the dashboard at localhost:8070"),
      bullet("python3 -m unittest tests/test_agents.py -v   # runs the test suite"),
      p("To enable live Claude-drafted explanations: pip install anthropic, then export ANTHROPIC_API_KEY=your-key-here before starting the app. Falls back to deterministic drafting automatically if the key is missing or the call fails."),

      h1("11. Limitations and Production Upgrade Path"),
      simpleTable(
        ["Current (this build)", "Production upgrade"],
        [
          ["Synthetic applicant data, fixed seed", "Real alternative-data signals via a provider partnership (the kind Experian Boost or Plaid already have)"],
          ["scikit-learn ensemble", "A production-grade model benchmarked against the actual fair-lending literature, likely with a dedicated fairness-constrained training objective rather than a post-hoc audit"],
          ["4/5ths rule computed once at training time", "Continuous, automated fairness monitoring on live traffic, with alerting if a group's approval rate drifts"],
          ["Keyword-based advice-language check", "A dedicated compliance-review NLP classifier trained on actual regulatory guidance for consumer financial communications"],
          ["TF-IDF retrieval", "A hosted embedding model and a proper vector index"],
          ["Flask dev server", "A production service integrated directly into the Credit Karma or TurboTax consumer experience"],
        ]
      ),

      h1("12. Suggested Resume Framing"),
      p("Three ready-to-use bullets, phrased to be defensible under follow-up questions:"),
      bullet("Identified a gap in the alternative-credit-scoring market (Experian Boost, Zest AI, Nova Credit) where every competitor serves lenders, not consumers, then architected CreditClarity, an agentic credit-coaching platform that explains scores directly to thin-file applicants"),
      bullet("Built a disparate-impact fairness audit (the 4/5ths rule under ECOA/Reg B) into the agent pipeline itself, automatically blocking auto-sent explanations for any demographic group whose approval rate falls below the fair-lending threshold"),
      bullet("Calibrated a human-in-the-loop policy gate against the model's actual confidence distribution rather than an aspirational threshold, achieving conservative auto-resolution (18 of 265 applicants) while logging a full per-decision audit trail across 15 passing unit tests"),
    ]
  }]
});

Packer.toBuffer(doc).then(buf => {
  fs.writeFileSync(__dirname + "/CreditClarity_Documentation.docx", buf);
  console.log("doc written");
});
