import argparse
import io
import re
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader

VIREMENT = re.compile(r'Internet Banking E-', re.IGNORECASE)
REFERENCE = re.compile(r'TRANSFER\s*(\d+)', re.IGNORECASE)
COMPTE = re.compile(r'\d[\d*]*\*+[\d*]*')
MONTANT = re.compile(r'\$\s*([\d,]+\.\d{2})')
DATE = re.compile(r'^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d', re.IGNORECASE)


def lignes_pdf(source):
    for page in PdfReader(source).pages:
        texte = page.extract_text()
        if not texte:
            raise ValueError('Une page ne contient pas de texte extractible.')
        for ligne in texte.splitlines():
            ligne = ligne.strip()
            if not ligne or ligne.startswith(('DATE TRANSACTIONS', 'https://')):
                continue
            if 'Deposit Account Details | CIBC Online Banking' in ligne:
                continue
            yield ligne


def extraire_virements(source, nom_fichier):
    lignes = list(lignes_pdf(source))
    transactions, anomalies = [], []
    for i, ligne in enumerate(lignes):
        if not VIREMENT.search(ligne):
            continue
        reference = None
        nom = []
        montant = None
        compte_trouve = False
        for suivante in lignes[i + 1:]:
            if VIREMENT.search(suivante) or DATE.match(suivante):
                break
            ref = REFERENCE.search(suivante)
            if ref:
                reference = ref.group(1)
                suivante = suivante[ref.end():].strip()
            sommes = MONTANT.findall(suivante)
            if sommes:
                if montant is None:
                    montant = Decimal(sommes[0].replace(',', ''))
                suivante = MONTANT.sub('', suivante).strip()
            compte = COMPTE.search(suivante)
            if compte:
                suivante = suivante[:compte.start()].strip()
                compte_trouve = True
            if suivante and reference and not re.search(r'\d', suivante):
                nom.append(suivante)
            if compte_trouve and montant is not None:
                break
        personne = ' '.join(nom).upper()
        if not reference or not personne or montant is None or not compte_trouve:
            anomalies.append(f'{nom_fichier} : virement {reference or "sans référence"} incomplet')
            continue
        transactions.append((reference, personne, montant, nom_fichier))
    return transactions, anomalies


def afficher_resultats(transactions, anomalies):
    resultats = defaultdict(list)
    references = {}
    for reference, personne, montant, fichier in transactions:
        if reference in references:
            anomalies.append(f'{fichier} : référence {reference} déjà présente dans {references[reference]} ; doublon ignoré')
            continue
        references[reference] = fichier
        resultats[personne].append(montant)

    print('\nRÉSULTAT DES VIREMENTS INTERAC PAR PERSONNE')
    for personne, montants in sorted(resultats.items()):
        print(f'\nPersonne : {personne}')
        print(f'  Nombre : {len(montants)}')
        print(f'  Montants : {", ".join(f"{m:,.2f} $" for m in montants)}')
        print(f'  Total : {sum(montants):,.2f} $')
    print(f'\nNOMBRE TOTAL : {len(references)}')
    print(f'TOTAL GÉNÉRAL : {sum((sum(m) for m in resultats.values()), Decimal(0)):,.2f} $')
    if anomalies:
        print('\nÀ VÉRIFIER :', file=sys.stderr)
        for anomalie in anomalies:
            print(f'  - {anomalie}', file=sys.stderr)


def extraire_virements_cibc(dossier_pdf):
    dossier = Path(dossier_pdf).expanduser()
    if not dossier.is_dir():
        raise ValueError(f'Dossier introuvable : {dossier}')
    fichiers = sorted(f for f in dossier.iterdir() if f.is_file() and f.suffix.lower() == '.pdf')
    if not fichiers:
        raise ValueError(f'Aucun PDF trouvé dans {dossier}')
    transactions, anomalies = [], []
    for fichier in fichiers:
        print(f'Analyse : {fichier.name}')
        try:
            trouves, erreurs = extraire_virements(fichier, fichier.name)
            transactions.extend(trouves)
            anomalies.extend(erreurs)
        except Exception as erreur:
            anomalies.append(f'{fichier.name} : lecture impossible ({erreur})')
    afficher_resultats(transactions, anomalies)
    return transactions, anomalies


def lister_drive(service, requete):
    fichiers = []
    token = None
    while True:
        page = service.files().list(q=requete, pageSize=100, pageToken=token,
                                    fields='nextPageToken, files(id, name)').execute()
        fichiers.extend(page.get('files', []))
        token = page.get('nextPageToken')
        if not token:
            return fichiers


def analyser_cibc_drive(service_drive, nom_dossier_parent='CIBC'):
    from googleapiclient.http import MediaIoBaseDownload

    nom = nom_dossier_parent.replace('\\', '\\\\').replace("'", "\\'")
    dossiers = lister_drive(service_drive, f"mimeType = 'application/vnd.google-apps.folder' and name = '{nom}' and trashed = false")
    if len(dossiers) != 1:
        raise ValueError(f'{len(dossiers)} dossiers nommés {nom_dossier_parent!r} trouvés ; il en faut un seul.')
    fichiers = lister_drive(service_drive, f"'{dossiers[0]['id']}' in parents and mimeType = 'application/pdf' and trashed = false")
    if not fichiers:
        raise ValueError('Aucun PDF trouvé dans le dossier Drive.')
    transactions, anomalies = [], []
    for fichier in fichiers:
        print(f"Analyse : {fichier['name']}")
        try:
            buffer = io.BytesIO()
            telechargement = MediaIoBaseDownload(buffer, service_drive.files().get_media(fileId=fichier['id']))
            termine = False
            while not termine:
                _, termine = telechargement.next_chunk()
            buffer.seek(0)
            trouves, erreurs = extraire_virements(buffer, fichier['name'])
            transactions.extend(trouves)
            anomalies.extend(erreurs)
        except Exception as erreur:
            anomalies.append(f"{fichier['name']} : lecture impossible ({erreur})")
    afficher_resultats(transactions, anomalies)
    return transactions, anomalies


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Analyse les virements Interac des PDF CIBC dans un dossier local.')
    parser.add_argument('dossier', nargs='?', default=Path(__file__).resolve().parent.parent / 'CIBC',
                        help='Dossier contenant les PDF CIBC (par défaut : dossier CIBC voisin de ce script)')
    args = parser.parse_args()
    try:
        _, anomalies = extraire_virements_cibc(args.dossier)
        if anomalies:
            sys.exit(1)
    except ValueError as erreur:
        parser.exit(1, f'Erreur : {erreur}\n')
