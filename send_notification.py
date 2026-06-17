#!/usr/bin/env python3
"""
send_notification.py - Safe email notification script for GitHub Actions (no attachments)
"""

import os
import sys
import smtplib
import subprocess
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from datetime import datetime, UTC
from typing import Optional


def get_env_or_exit(name: str, default: Optional[str] = None) -> str:
    value = os.getenv(name, default)
    if value is None:
        print(f"ERROR: Missing required env: {name}", file=sys.stderr)
        sys.exit(2)
    return value


def get_commit_message():
    try:
        msg = subprocess.check_output(["git", "log", "-1", "--pretty=%B"], stderr=subprocess.STDOUT).decode("utf-8").strip()
        return msg or "(empty commit message)"
    except Exception as e:
        print(f"Warning: Could not get commit message: {e}", file=sys.stderr)
        return "(unable to read commit message)"


def load_template(path: str = "notification-template.html") -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        print(f"WARNING: Template '{path}' not found → using fallback", file=sys.stderr)
        return """
        <html><body>
        <h2>{{STATUS_TITLE}}</h2>
        <p>{{MAIN_MESSAGE}}</p>
        <p>Repository: {{REPO}}</p>
        <p>Branch: {{BRANCH}}</p>
        <p>Commit ID: {{COMMIT_SHA}}</p>
        <p>Commit Message: {{COMMIT_MSG}}</p>
        <p>Triggered by: {{ACTOR}}</p>
        <p>Image Tag: {{IMAGE_TAG}}</p>
        <p>Run: <a href="{{RUN_URL}}">View Workflow Run</a></p>
        <p>{{SUCCESS_MESSAGE}}</p>
        </body></html>
        """


def prepare_email_content(status: str) -> tuple[dict, list[str]]:
    status = status.upper().strip()

    data = {
        "STATUS_TITLE": "Pipeline Notification",
        "STATUS_CLASS": "",
        "MAIN_MESSAGE": "Pipeline update notification",
        "REPO": os.getenv("GITHUB_REPOSITORY", "unknown/repo"),
        "BRANCH": os.getenv("GITHUB_REF_NAME", "unknown"),
        "COMMIT_SHA": os.getenv("GITHUB_SHA", "unknown")[:12],
        "COMMIT_MSG": get_commit_message(),
        "ACTOR": os.getenv("GITHUB_ACTOR", "unknown"),
        "RUN_URL": f"https://github.com/{os.getenv('GITHUB_REPOSITORY', 'unknown/repo')}/actions/runs/{os.getenv('GITHUB_RUN_ID', 'unknown')}",
        "IMAGE_TAG": os.getenv("IMAGE_TAG", "N/A"),
        "SUCCESS_MESSAGE": "",
    }

    recipients_str = ""

    if status == "DEPLOY_SUCCESS":
        data.update({
            "STATUS_TITLE": "DEPLOY SUCCEEDED",
            "STATUS_CLASS": "success",
            "MAIN_MESSAGE": "New version successfully deployed to dev namespace.",
            "SUCCESS_MESSAGE": "✅ Application is live in dev environment.",
        })
        recipients_str = get_env_or_exit("NOTIFY_SUCCESS")

    elif status == "BUILD_FAILED":
        data.update({
            "STATUS_TITLE": "BUILD FAILED",
            "STATUS_CLASS": "failure",
            "MAIN_MESSAGE": "Docker image build & push failed.",
        })
        recipients_str = get_env_or_exit("NOTIFY_FAILURE")

    elif status == "DEPLOY_FAILED":
        data.update({
            "STATUS_TITLE": "DEPLOY FAILED",
            "STATUS_CLASS": "failure",
            "MAIN_MESSAGE": "Helm deployment failed (rollback performed).",
        })
        recipients_str = get_env_or_exit("NOTIFY_FAILURE")

    else:
        print(f"ERROR: Unsupported status: '{status}'", file=sys.stderr)
        sys.exit(1)

    recipients = [r.strip() for r in recipients_str.split(",") if r.strip()]

    if not recipients:
        print("WARNING: No valid email recipients configured → email will not be sent", file=sys.stderr)

    return data, recipients


def render_template(template: str, data: dict) -> str:
    html = template
    for key, value in data.items():
        html = html.replace(f"{{{{{key}}}}}", str(value))
    return html


def send_email(html_content: str, recipients: list[str], subject: str) -> None:
    if not recipients:
        print("No recipients → skipping send")
        return

    smtp_host = get_env_or_exit("SMTP_HOST")
    smtp_port = int(get_env_or_exit("SMTP_PORT", "587"))
    smtp_user = get_env_or_exit("SMTP_USER")
    smtp_pass = get_env_or_exit("SMTP_PASS")
    from_addr = os.getenv("FROM_ADDRESS", smtp_user)

    print(f"DEBUG SMTP: host   = '{smtp_host}'")
    print(f"DEBUG SMTP: port   = {smtp_port}")
    print(f"DEBUG SMTP: user   = '{smtp_user}'")
    print(f"DEBUG SMTP: from   = '{from_addr}'")

    msg = MIMEMultipart()
    msg["Subject"] = subject
    msg["From"] = f"Y0 Deployment Status <{from_addr}>"
    msg["To"] = ", ".join(recipients)
    msg.attach(MIMEText(html_content, "html"))

    try:
        print("Connecting to SMTP server...")
        if smtp_port == 465:
            server = smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=30)
        else:
            server = smtplib.SMTP(smtp_host, smtp_port, timeout=30)
            print("Starting TLS...")
            server.starttls()
        print("Logging in...")
        server.login(smtp_user, smtp_pass)
        print("Sending email...")
        server.sendmail(from_addr, recipients, msg.as_string())
        print("Email sent successfully")
        server.quit()
    except Exception as e:
        print(f"ERROR: Failed to send email: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(3)


def main():
    if len(sys.argv) < 2:
        print("Usage: python send_notification.py <STATUS>")
        sys.exit(1)

    status = sys.argv[1].upper()

    data, recipients = prepare_email_content(status)

    run_number = os.getenv("GITHUB_RUN_NUMBER", "unknown")
    subject = f"{data['REPO']}  {data['STATUS_TITLE']}"
    if data["IMAGE_TAG"] != "N/A":
        subject += f" — {data['IMAGE_TAG']}"

    template = load_template()
    html = render_template(template, data)
    send_email(html, recipients, subject)


if __name__ == "__main__":
    main()
