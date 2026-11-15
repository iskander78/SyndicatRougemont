import os
import json
from pathlib import Path
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

def telecharger_dossier_drive(folder_name: str) -> Path:
    creds_json = os.environ.get("GDRIVE_CREDENTIALS_JSON")
    parent_id = os.environ.get("GD_SYNDICAT_ROUGEMONT")
    
    creds = service_account.Credentials.from_service_account_info(
        json.loads(creds_json),
        scopes=["https://www.googleapis.com/auth/drive.readonly"]
    )
    service = build("drive", "v3", credentials=creds, cache_discovery=False)

    # Recherche du sous-dossier
    query = f"'{parent_id}' in parents and name = '{folder_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    res = service.files().list(q=query, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
    folders = res.get("files", [])
    
    if not folders:
        raise ValueError(f"Dossier {folder_name} introuvable")
    
    target_id = folders[0]["id"]
    local_dir = Path(folder_name)
    local_dir.mkdir(parents=True, exist_ok=True)

    # Téléchargement de TOUS les fichiers (plus de filtre PDF)
    query_files = f"'{target_id}' in parents and trashed=false"
    page_token = None
    
    while True:
        res_files = service.files().list(
            q=query_files, pageToken=page_token,
            fields="nextPageToken, files(id, name, mimeType)",
            supportsAllDrives=True, includeItemsFromAllDrives=True
        ).execute()
        
        for f in res_files.get("files", []):
            # On ignore les sous-dossiers s'il y en a, on prend que les fichiers
            if f.get("mimeType") == "application/vnd.google-apps.folder":
                continue
                
            file_path = local_dir / f["name"]
            request = service.files().get_media(fileId=f["id"], supportsAllDrives=True)
            with open(file_path, "wb") as fh:
                downloader = MediaIoBaseDownload(fh, request)
                done = False
                while not done:
                    _, done = downloader.next_chunk()
                    
        page_token = res_files.get("nextPageToken")
        if not page_token:
            break
            
    return local_dir
