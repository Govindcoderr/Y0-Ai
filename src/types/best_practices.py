from langsmith import traceable


@traceable(name="discovery_best_practices")
def get_best_practices(self, techniques) -> str:
    """Return workflow design best practices based on detected techniques."""

    practices = []

    for technique in techniques:
        value = technique.value

        # ------------------------------------------------------------------
        # Scheduling
        # ------------------------------------------------------------------
        if value == "scheduling":
            practices.extend([
                "Use SCHEDULE TRIGGER for recurring workflows.",
                "Configure cron expression or interval carefully.",
            ])

        # ------------------------------------------------------------------
        # API Integration
        # ------------------------------------------------------------------
        elif value == "api_integration":
            practices.extend([
                "Prefer dedicated integration nodes when available (Slack, GitHub, Shopify, Gmail, etc.).",
                "Use HTTP REQUEST only when no native integration exists.",
            ])

        # ------------------------------------------------------------------
        # Data Transformation
        # ------------------------------------------------------------------
        elif value == "data_transformation":
            practices.extend([
                "Use EDIT FIELDS (SET) for field mapping.",
                "Use FILTER before processing unnecessary records.",
                "Use SORT and LIMIT only after filtering.",
                "Use CODE only for transformations impossible with native nodes.",
                "Keep transformations modular."
            ])

        # ------------------------------------------------------------------
        # Notifications
        # ------------------------------------------------------------------
        elif value == "notification":
            practices.extend([
                "Use Gmail for mail notifications.",
                "Use Slack for internal alerts.",
                "Use Discord when sending community notifications.",
                "Keep notification messages concise.",
                "Include execution status or important metadata."
            ])

        # ------------------------------------------------------------------
        # Chatbot
        # ------------------------------------------------------------------
        elif value == "chatbot":
            practices.extend([
                "Use WEBHOOK or ON FORM SUBMISSION to receive user input.",
                "Use MISTRAL AI, TEXTCORTEX AI, Q0 AI or DEUTSCHLANDGPT for AI responses.",
                "Validate incoming user input.",
                "Store conversation history if required.",
                "Add conditional routing using IF or SWITCH."
            ])

        # ------------------------------------------------------------------
        # Data Analysis
        # ------------------------------------------------------------------
        elif value == "data_analysis":
            practices.extend([
                "Filter unnecessary records before analysis.",
                "Use CODE only for complex calculations.",
                "Sort data before generating summaries.",
                "Keep datasets small where possible."
            ])

        # ------------------------------------------------------------------
        # Form Input
        # ------------------------------------------------------------------
        elif value == "form_input":
            practices.extend([
                "Use ON FORM SUBMISSION as the trigger.",
                "Reject incomplete submissions early.",
            ])

        # ------------------------------------------------------------------
        # Monitoring
        # ------------------------------------------------------------------
        elif value == "monitoring":
            practices.extend([
                "Use SCHEDULE TRIGGER for periodic health checks.",
                "Use HTTP REQUEST to verify service availability.",
                "Notify failures through Slack, Gmail or Discord.",
                "Log important response details."
            ])

        # ------------------------------------------------------------------
        # Scraping
        # ------------------------------------------------------------------
        elif value == "scraping":
            practices.extend([
                "Prefer SCRAPFLY or BROWSE AI for website extraction.",
                "Use SCRAPEGRAPHAI for AI-assisted scraping.",
                "Use EXA for search-based retrieval.",
                "Respect robots.txt and website terms.",
                "Avoid excessive request frequency."
            ])

        # ------------------------------------------------------------------
        # Enrichment
        # ------------------------------------------------------------------
        elif value == "enrichment":
            practices.extend([
                "Use HUNTER for email enrichment.",
                "Use EMAILVALIDATION or MAILCHECK before sending emails.",
                "Use AGIFY when demographic estimation is required.",
                "Validate enriched data before storage."
            ])

        # ------------------------------------------------------------------
        # Scraping + Research
        # ------------------------------------------------------------------
        elif value == "scraping_and_research":
            practices.extend([
                "Combine EXA with SCRAPFLY or BROWSE AI.",
                "Extract only required information.",
                "Filter duplicate results.",
                "Store research results in Notion, Airtable or Google Sheets."
            ])

        # ------------------------------------------------------------------
        # Triage
        # ------------------------------------------------------------------
        elif value == "triage":
            practices.extend([
                "Use IF or SWITCH for routing decisions.",
                "Evaluate highest-priority conditions first.",
                "Keep each branch focused on one responsibility.",
                "Send failed records to notification nodes."
            ])

        # ------------------------------------------------------------------
        # Content Generation
        # ------------------------------------------------------------------
        elif value == "content_generation":
            practices.extend([
                "Use Q0 AI, MISTRAL AI or TEXTCORTEX AI.",
                "Review AI-generated output before publishing.",
                "Store generated content in Google Docs, Notion or Coda.",
                "Keep prompts specific."
            ])

        # ------------------------------------------------------------------
        # Document Processing
        # ------------------------------------------------------------------
        elif value == "document_processing":
            practices.extend([
                "Use AIRPARSER for structured extraction.",
                "Use PDF_VECTOR when semantic search is needed.",
                "Use PDFMONKEY when generating PDFs.",
                "Validate extracted fields before downstream actions."
            ])

        # ------------------------------------------------------------------
        # Data Extraction
        # ------------------------------------------------------------------
        elif value == "data_extraction":
            practices.extend([
                "Use AIRPARSER for structured extraction.",
                "Use SCRAPFLY or BROWSE AI for web extraction.",
                "Use EDIT FIELDS to normalize extracted values.",
                "Validate missing or malformed fields."
            ])

        # ------------------------------------------------------------------
        # Knowledge Base
        # ------------------------------------------------------------------
        elif value == "knowledge_base":
            practices.extend([
                "Store structured knowledge in Notion, Airtable, Coda or Google Sheets.",
                "Keep schemas consistent.",
                "Avoid duplicate records.",
                "Update existing entries instead of creating duplicates."
            ])

        # ------------------------------------------------------------------
        # Human in the Loop
        # ------------------------------------------------------------------
        elif value == "human_in_the_loop":
            practices.extend([
                "Route approval requests through Slack, Gmail or Discord.",
                "Pause automation until approval when necessary.",
                "Record reviewer decisions.",
                "Resume workflow only after explicit approval."
            ])

    if not practices:
        return "No specific workflow best practices."

    # Remove duplicate recommendations while preserving order.
    unique = list(dict.fromkeys(practices))

    return "\n".join(f"- {item}" for item in unique)


