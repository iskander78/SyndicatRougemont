import argparse
import io
import json
import re
import sys
import warnings
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from pypdf import PdfReader
from gdrive_utils import telecharger_dossier_drive

# Masquer les avertissements de polices PDF
warnings.filterwarnings("ignore", message=".*FontBBox.*")

VIREMENT = re.compile(r'Internet Banking E-', re.IGNORECASE)
MOBILE_DEP = re.compile(r'MOBILE\s*DEPOSIT', re.IGNORECASE)
REFERENCE = re.compile(r'TRANSFER\s*(\d+)', re.IGNORECASE)
COMPTE = re.compile(r'\d[\d*]*\*+[\d*]*')
MONTANT = re.compile(r'\$\s*([\d,]+\.\d{2})')
DATE = re.compile(r'^(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s*\d{4}', re.IGNORECASE)


def charger_config():
    config_path = Path(__file__).resolve().parent / 'config.json'
    if not config_path.is_file():
        print(f"Attention : Fichier config.json introuvable à {config_path}", file=sys.stderr)
        return None
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except json.JSONDecodeError as e:
        print(f"Erreur de syntaxe dans config.json : {e}", file=sys.stderr)
        sys.exit(1)


def trouver_unite_par_exception(date_str, montant, config):
    if not config or 'unites' not in config or not date_str:
        return None, None
    
    date_propre = re.sub(r'\s+', ' ', date_str.strip().lower())
    for numero_unite, info in config['unites'].items():
        exceptions = info.get('exceptions_depots', [])
        proprietaire = info.get('proprietaire_principal', f'Unité {numero_unite}')
        for exc in exceptions:
            exc_date = re.sub(r'\s+', ' ', exc.get('date', '').strip().lower())
            exc_montant = Decimal(str(exc.get('montant', '0')))
            if exc_date == date_propre and exc_montant == abs(Decimal(str(montant))):
                return numero_unite, proprietaire
    return None, None


def trouver_unite(personne, config):
    if not config or 'unites' not in config:
        return None, None
    
    texte_cible = personne.lower()
    for numero_unite, info in config['unites'].items():
        mots_cles = info.get('mots_cles_recherche', [])
        proprietaire = info.get('proprietaire_principal', f'Unité {numero_unite}')
        for mot in mots_cles:
            if mot.lower() in texte_cible:
                return numero_unite, proprietaire
    return None, None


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


def extraire_transactions(source, nom_fichier):
    lignes = list(lignes_pdf(source))
    transactions, anomalies = [], []
    date_courante = None

    for i, ligne in enumerate(lignes):
        match_date = DATE.search(ligne)
        if match_date:
            date_courante = match_date.group(0)

        # 1. Extraction des virements Interac
        if VIREMENT.search(ligne):
            reference = None
            nom = []
            montant = None
            compte_trouve = False
            for suivante in lignes[i + 1:]:
                if VIREMENT.search(suivante) or MOBILE_DEP.search(suivante) or DATE.search(suivante):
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
            transactions.append(('interac', reference, personne, montant, nom_fichier, date_courante))

        # 2. Extraction stricte des dépôts mobiles (ignore les petits montants de frais <= 10$)
        elif MOBILE_DEP.search(ligne):
            montant = None
            for suivante in lignes[i + 1:]:
                if VIREMENT.search(suivante) or MOBILE_DEP.search(suivante) or DATE.search(suivante):
                    break
                sommes = MONTANT.findall(suivante)
                for s in sommes:
                    val = Decimal(s.replace(',', ''))
                    if val > Decimal('10.00'):
                        montant = val
                        break
                if montant is not None:
                    break
            
            if montant is not None and date_courante:
                transactions.append(('mobile', f"MOB-{date_courante}", "DÉPÔT MOBILE", montant, nom_fichier, date_courante))
            else:
                anomalies.append(f'{nom_fichier} : dépôt mobile incomplet ou montant introuvable')

    return transactions, anomalies


def afficher_resultats(transactions, anomalies, afficher_details=False):
    config = charger_config()
    resultats = defaultdict(list)
    references = {}
    
    for t_type, reference, personne, montant, fichier, date_txn in transactions:
        if t_type == 'interac':
            if reference in references:
                anomalies.append(f'{fichier} : référence {reference} déjà présente dans {references[reference]} ; doublon ignoré')
                continue
            references[reference] = fichier
            
            num_unite, proprio = trouver_unite(personne, config)
            if num_unite:
                cle_groupe = f"Unité {num_unite} ({proprio})"
            else:
                cle_groupe = f"Non rattaché ({personne})"
                anomalies.append(f'{fichier} : virement Interac de {montant} $ ({personne}, réf. {reference}) ne correspond à aucun mot-clé dans config.json')
            resultats[cle_groupe].append((reference, personne, montant, fichier, date_txn))
            
        elif t_type == 'mobile':
            num_unite, proprio = trouver_unite_par_exception(date_txn, montant, config)
            if num_unite:
                cle_groupe = f"Unité {num_unite} ({proprio})"
                libelle = f"DÉPÔT MOBILE (Chèque)"
            else:
                cle_groupe = f"Non rattaché (Dépôt Mobile du {date_txn})"
                libelle = "DÉPÔT MOBILE"
                anomalies.append(f'{fichier} : dépôt mobile de {montant} $ du {date_txn} ne correspond à aucune exception dans config.json')
            resultats[cle_groupe].append((reference, libelle, montant, fichier, date_txn))

    if afficher_details:
        for groupe, items in sorted(resultats.items()):
            print(f'\n--- {groupe.upper()} ---')
            for ref, pers, montant, fichier, dt in items:
                print(f"  {dt} | {montant:+,.2f} $ | {pers} ({ref}) | {fichier}")
            total_groupe = sum(m[2] for m in items)
            print(f"  Nombre : {len(items)} ; Total : {total_groupe:,.2f} $")

    print('\nRÉSULTAT DES TRANSACTIONS PAR UNITÉ')
    total_general = Decimal(0)
    for groupe, items in sorted(resultats.items()):
        total_groupe = sum(m[2] for m in items)
        total_general += total_groupe
        montant_fmt = f'{total_groupe:,.2f}'.replace(',', ' ').replace('.', ',')
        print(f'  {groupe} : {montant_fmt} $ ({len(items)} transaction(s))')
        
    print(f'\nNOMBRE TOTAL DE TRANSACTIONS : {len(transactions)}')
    total_gen_fmt = f'{total_general:,.2f}'.replace(',', ' ').replace('.', ',')
    print(f'TOTAL GÉNÉRAL : {total_gen_fmt} $')
    
    if anomalies:
        print('\nÀ VÉRIFIER :', file=sys.stderr)
        for anomalie in anomalies:
            print(f'  - {anomalie}', file=sys.stderr)


def extraire_virements_cibc(dossier_pdf, afficher_details=False):
    dossier = Path(dossier_pdf).expanduser()
    if not dossier.is_dir():
        raise ValueError(f'Dossier introuvable : {dossier}')
    fichiers = sorted(f for f in dossier.iterdir() if f.is_file() and f.suffix.lower() == '.pdf')
    if not fichiers:
        raise ValueError(f'Aucun PDF trouvé dans {dossier}')
    transactions, anomalies = [], []
    for fichier in fichiers:
        print(f'Analyse : {fichier.name}', file=sys.stderr)
        try:
            trouves, erreurs = extraire_transactions(fichier, fichier.name)
            transactions.extend(trouves)
            anomalies.extend(erreurs)
        except Exception as erreur:
            anomalies.append(f'{fichier.name} : lecture impossible ({erreur})')
    afficher_resultats(transactions, anomalies, afficher_details=afficher_details)
    return transactions, anomalies


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Analyse les virements et dépôts des PDF CIBC.')
    parser.add_argument('dossier', nargs='?', default="CIBC",
                        help='Nom du dossier Google Drive ou chemin local')
    parser.add_argument('--details', action='store_true',
                        help='Afficher le détail de chaque transaction')
    args = parser.parse_args()
    
    try:
        dossier_path = Path(args.dossier)
        if dossier_path.is_dir():
            dossier_cible = dossier_path
        else:
            print(f"Téléchargement du dossier '{args.dossier}' depuis Google Drive...", file=sys.stderr)
            dossier_cible = telecharger_dossier_drive(args.dossier)

        _, anomalies = extraire_virements_cibc(dossier_cible, afficher_details=args.details)
        if anomalies:
            sys.exit(1)
    except Exception as er:
        print(f'Erreur : {er}', file=sys.stderr)
        sys.exit(1)
