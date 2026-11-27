import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import os

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.compose"]


def get_gmail_service():
  creds = Credentials(
      token=None,
      refresh_token=os.environ["GMAIL_REFRESH_TOKEN"],
      token_uri="https://oauth2.googleapis.com/token",
      client_id=os.environ["GMAIL_CLIENT_ID"],
      client_secret=os.environ["GMAIL_CLIENT_SECRET"],
      scopes=SCOPES,
  )
  return build("gmail", "v1", credentials=creds)


def create_html_draft(
    html_content: str, subject: str, to_emails: list[str] | None = None
) -> str:
  service = get_gmail_service()

  message = MIMEMultipart("alternative")
  message["Subject"] = subject
  if to_emails:
    message["To"] = ", ".join(to_emails)
  message.attach(MIMEText(html_content, "html", "utf-8"))

  raw = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
  draft = (
      service.users()
      .drafts()
      .create(userId="me", body={"message": {"raw": raw}})
      .execute()
  )
  return draft["id"]
