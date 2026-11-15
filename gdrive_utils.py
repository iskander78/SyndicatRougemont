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
    folder_id: str = None,
    local_output_dir: str = "CIBC"
) -> Path:
    """
    Télécharge tous les PDF directement contenus dans un dossier Google Drive.

    Args:
        folder_id: Identifiant du dossier Google Drive. (S'il est vide, récupère GD_CIBC_FOLDERID)
        local_output_dir: Répertoire local de destination.

    Returns:
        Path du répertoire contenant les PDF téléchargés.
    """
    # Si aucun folder_id n'est spécifié, on va chercher la variable globale du projet GitHub
    if not folder_id:
        folder_id = os.environ.get("GD_CIBC_FOLDERID")

    if not folder_id:
        raise ValueError(
            "Aucun identifiant de dossier Google Drive fourni et la variable d'environnement GD_CIBC_FOLDERID est introuvable."
        )

    creds_json = os.environ.get("GDRIVE_CREDENTIALS_JSON")

    if not creds_json:
        raise ValueError(
            "La variable GDRIVE_CREDENTIALS_JSON est introuvable."
        )

    creds_dict = json.loads(creds_json)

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

    # Récupération de tous les fichiers, y compris les pages suivantes.
    items = []
    page_token = None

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
            logging.warning("Nom de fichier invalide : %s", file_id)
            continue

        file_path = local_dir / file_name

        # Évite d'écraser un autre fichier ayant le même nom.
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
                    status, done = downloader.next_chunk()

            # Le fichier devient visible sous son nom définitif
            # uniquement lorsque le téléchargement est terminé.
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
