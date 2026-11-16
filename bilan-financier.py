import argparse
import csv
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


def charger_payments_csv(config):
    """Charge le fichier payments.csv et retourne une liste de transactions d'achats/dépenses."""
    csv_path = Path(__file__).resolve().parent / 'payments.csv'
    achats = []
    if not csv_path.is_file():
        return achats
    
    try:
        with open(csv_path, mode='r', encoding='utf-8') as f:
            lecteur = csv.reader(f)
            for ligne in lecteur:
                if not ligne or len(ligne) < 4:
                    continue
                date_str, num_unite_str, montant_str, description = ligne[0].strip(), ligne[1].strip(), ligne[2].strip(), ligne[3].strip()
                montant = Decimal(montant_str.replace(',', ''))
                
                # Associer au propriétaire via le config
                num_unite = str(num_unite_str)
                proprio = f"Unité {num_unite}"
                if config and 'unites' in config and num_unite in config['unites']:
                    proprio = config['unites'][num_unite].get('proprietaire_principal', proprio)
                
                cle_groupe = f"Unité {num_unite} ({proprio})"
                achats.append((cle_groupe, date_str, montant, description))
    except Exception as e:
        print(f"Erreur lors de la lecture de payments.csv : {e}", file=sys.stderr)
    
    return achats


def trouver_exception_par_date(date_str, config):
    if not config or 'unites' not in config or not date_str:
        return None, None, None
    
    date_propre = re.sub(r'\s+', ' ', date_str.strip().lower())
    for numero_unite, info in config['unites'].items():
        exceptions = info.get('exceptions_depots', [])
        proprietaire = info.get('proprietaire_principal', f'Unité {numero_unite}')
        for exc in exceptions:
            exc_date = re.sub(r'\s+', ' ', exc.get('date', '').strip().lower())
            if exc_date == date_propre:
                montant_config = Decimal(str(exc.get('montant', '0')))
                return numero_unite, proprietaire, montant_config
    return None, None, None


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


def extraire_transactions(source, nom_fichier, config):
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

        # 2. Extraction des dépôts mobiles (sécurisée par config.json via la date)
        elif MOBILE_DEP.search(ligne):
            num_unite, proprio, montant_config = trouver_exception_par_date(date_courante, config)
            if montant_config is not None:
                transactions.append(('mobile', f"MOB-{date_courante}", "DÉPÔT MOBILE", montant_config, nom_fichier, date_courante))
            else:
                anomalies.append(f'{nom_fichier} : dépôt mobile du {date_courante} ne correspond à aucune exception dans config.json')

    return transactions, anomalies


def afficher_resultats(transactions, anomalies, config, afficher_details=False):
    resultats = defaultdict(list)
    references = {}
    
    # 1. Traiter les virements bancaires et dépôts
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
            num_unite, proprio, _ = trouver_exception_par_date(date_txn, config)
            if num_unite:
                cle_groupe = f"Unité {num_unite} ({proprio})"
                libelle = f"DÉPÔT MOBILE (Chèque)"
            else:
                cle_groupe = f"Non rattaché (Dépôt Mobile du {date_txn})"
                libelle = "DÉPÔT MOBILE"
            resultats[cle_groupe].append((reference, libelle, montant, fichier, date_txn))

    # 2. Intégrer les dépenses/achats depuis payments.csv
    achats_csv = charger_payments_csv(config)
    
    if afficher_details and achats_csv:
        print('\n--- ACHATS / DÉPENSES (PAYMENTS.CSV) ---')
        for groupe, dt, montant, desc in achats_csv:
            print(f"  {dt} | {montant:+,.2f} $ | [{groupe}] {desc}")

    print('\nRÉSULTAT DES TRANSACTIONS ET PAIEMENTS PAR UNITÉ')
    total_general = Decimal(0)
    
    # Fusionner les clés pour l'affichage global
    toutes_unites = set(resultats.keys()).union(set(a[0] for a in achats_csv))
    
    for groupe in sorted(toutes_unites):
        items_bancaires = resultats.get(groupe, [])
        items_achats = [a for a in achats_csv if a[0] == groupe]
        
        total_bancaire = sum(m[2] for m in items_bancaires)
        total_achats = sum(a[2] for a in items_achats)
        total_groupe = total_bancaire + total_achats
        total_general += total_groupe
        
        montant_fmt = f'{total_groupe:,.2f}'.replace(',', ' ').replace('.', ',')
        print(f'  {groupe} : {montant_fmt} $ ({len(items_bancaires)} virement(s), {len(items_achats)} achat(s))')
        
        if afficher_details:
            for ref, pers, montant, fichier, dt in items_bancaires:
                print(f"    [Virement] {dt} | {montant:+,.2f} $ | {pers} ({ref})")
            for _, dt, montant, desc in items_achats:
                print(f"    [Achat]    {dt} | {montant:+,.2f} $ | {desc}")
        
    print(f'\nNOMBRE TOTAL DE TRANSACTIONS BANCAIRES : {len(transactions)}')
    total_gen_fmt = f'{total_general:,.2f}'.replace(',', ' ').replace('.', ',')
    print(f'TOTAL GÉNÉRAL (Bancaire + Achats) : {total_gen_fmt} $')
    
    if anomalies:
        print('\nÀ VÉRIFIER :', file=sys.stderr)
        for anomalie in anomalies:
            print(f'  - {anomalie}', file=sys.stderr)


def extraire_virements_cibc(dossier_pdf, config, afficher_details=False):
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
            trouves, erreurs = extraire_transactions(fichier, fichier.name, config)
            transactions.extend(trouves)
            anomalies.extend(erreurs)
        except Exception as erreur:
            anomalies.append(f'{fichier.name} : lecture impossible ({erreur})')
    afficher_resultats(transactions, anomalies, config, afficher_details=afficher_details)
    return transactions, anomalies


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Analyse les virements et dépôts des PDF CIBC ainsi que payments.csv.')
    parser.add_argument('dossier', nargs='?', default="CIBC",
                        help='Nom du dossier Google Drive ou chemin local')
    parser.add_argument('--details', action='store_true',
                        help='Afficher le détail de chaque transaction et achat')
    args = parser.parse_args()
    
    try:
        config = charger_config()
        dossier_path = Path(args.dossier)
        if dossier_path.is_dir():
            dossier_cible = dossier_path
        else:
            print(f"Téléchargement du dossier '{args.dossier}' depuis Google Drive...", file=sys.stderr)
            dossier_cible = telecharger_dossier_drive(args.dossier)

        _, anomalies = extraire_virements_cibc(dossier_cible, config, afficher_details=args.details)
        if anomalies:
            sys.exit(1)
    except Exception as er:
        print(f'Erreur : {er}', file=sys.stderr)
        sys.exit(1)
