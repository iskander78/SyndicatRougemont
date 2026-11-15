import os
import json
import logging
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

def telecharger_dossier_drive(
    folder_id: str,
    local_output_dir: str
) -> Path:
    
    creds_json = os.environ.get("GDRIVE_CREDENTIALS_JSON")

    if not creds_json:
        raise ValueError("La variable GDRIVE_CREDENTIALS_JSON est introuvable.")

    creds_dict = json.loads(creds_json)
    
    # 🔍 LIGNE DE VÉRIFICATION : Affiche l'e-mail du robot dans les logs GitHub
    logging.info("Utilisation du compte de service : %s", creds_dict.get("client_email"))
    
    folder_id = folder_id.strip()

    credentials = service_account.Credentials.from_service_account_info(
        creds_dict,
        scopes=SCOPES
    )

    service = build(
        "drive",
        "v3",
        credentials=credentials,
        cache_discovery=False
    )

    local_dir = Path(local_output_dir)
    local_dir.mkdir(parents=True, exist_ok=True)

    query = (
        f"'{folder_id}' in parents "
        "and mimeType='application/pdf' "
        "and trashed=false"
    )

    items = []
    page_token = None

    try:
        results = service.files().list(
            q="name = 'CIBC' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
            pageSize=100,
            fields="files(id, name, mimeType, parents, driveId)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()
    
        logging.info("RÉSULTATS : %s", results.get("files", []))
    
    except Exception:
        logging.exception("ERREUR RECHERCHE CIBC")
        raise

    while True:
        results = service.files().list(
            q=query,
            pageSize=1000,
            pageToken=page_token,
            fields="nextPageToken, files(id, name)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()

        items.extend(results.get("files", []))
        page_token = results.get("nextPageToken")

        if not page_token:
            break

    if not items:
        logging.warning(
            "Aucun PDF trouvé dans le dossier Drive : %s",
            folder_id
        )
        return local_dir

    logging.info("%d PDF trouvé(s) dans Google Drive.", len(items))

    for item in items:
        file_id = item["id"]
        file_name = Path(item["name"]).name

        if not file_name:
            continue

        file_path = local_dir / file_name

        if file_path.exists():
            file_path = local_dir / f"{file_path.stem}_{file_id[:8]}{file_path.suffix}"

        temp_path = file_path.with_name(file_path.name + ".part")

        logging.info("Téléchargement : %s", file_name)

        try:
            request = service.files().get_media(
                fileId=file_id,
                supportsAllDrives=True
            )

            with open(temp_path, "wb") as f:
                downloader = MediaIoBaseDownload(
                    f,
                    request,
                    chunksize=10 * 1024 * 1024
                )

                done = False
                while not done:
                    _, done = downloader.next_chunk()

            os.replace(temp_path, file_path)
            logging.info("Téléchargé : %s", file_path.name)

        except Exception:
            temp_path.unlink(missing_ok=True)
            logging.exception(
                "Erreur pendant le téléchargement de %s",
                file_name
            )
            raise

    logging.info("Téléchargement terminé : %d fichier(s).", len(items))
    return local_dir
