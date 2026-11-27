import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import os

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]


def get_gmail_service():
  for nom in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET", "GMAIL_REFRESH_TOKEN"):
    val = os.environ.get(nom, "")
    print(f"{nom}: présent={bool(val)}, longueur={len(val)}")
  creds = Credentials(
      token=None,
      refresh_token=os.environ["GMAIL_REFRESH_TOKEN"],
      token_uri="https://oauth2.googleapis.com/token",
      client_id=os.environ["GMAIL_CLIENT_ID"],
      client_secret=os.environ["GMAIL_CLIENT_SECRET"],
      scopes=SCOPES,
  )
  return build("gmail", "v1", credentials=creds)


def create_html_draft(html_content: str, subject: str, to_emails: list | None = None) -> str:
    service = get_gmail_service()

    message = MIMEMultipart("alternative")
    message["Subject"] = subject

    emails_propres: list[str] = []
    if to_emails:
        for item in to_emails:
            if isinstance(item, list):
                emails_propres.extend([e.strip() for e in item if isinstance(e, str) and e.strip()])
            elif isinstance(item, str) and item.strip():
                emails_propres.append(item.strip())

    if emails_propres:
        message["To"] = ", ".join(emails_propres)

    message.attach(MIMEText(html_content, "html", "utf-8"))

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
    draft = (
        service.users()
        .drafts()
        .create(userId="me", body={"message": {"raw": raw}})
        .execute()
    )
    return draft["id"]
