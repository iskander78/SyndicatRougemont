import argparse
import os
import re
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pdfplumber

from banqueVirements import lignes_pdf
from gdrive_utils import telecharger_dossier_drive

DATE = re.compile(r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),\s*(\d{4})\b', re.IGNORECASE)
MONTANT = re.compile(r'\$\s*([\d,]+\.\d{2})')


def categorie(description):
    texte = description.upper()
    if 'INTERNET BANKING E-' in texte:
        return 'Virements Interac'
    if re.search(r'\bCHEQUE\b|\bCHECK\b', texte):
        return 'Chèques'
    if 'BENEVA' in texte or 'LA CAPITALE' in texte:
        return 'Assurance présumée (Beneva / La Capitale)'
    if 'ELECTRONIC FUNDS TRANSFER' in texte or 'BILL PAYMENT' in texte:
        return 'Autres paiements électroniques à vérifier'
    if 'FEE' in texte and 'WAIVER' in texte:
        return 'Remises de frais bancaires (BALANCE FEE WAIVER)'
    if 'MOBILEDEPOSIT' in texte.replace(' ', ''):
        return 'Dépôts mobiles'
    if 'ACCOUNT' in texte and 'FEE' in texte:
        return 'Frais de compte (ACCOUNT FEE)'
    return 'Autres transactions à vérifier'


def montants_et_sens(fichier):
    resultat = []
    with pdfplumber.open(fichier) as pdf:
        for page in pdf.pages:
            mots = page.extract_words()
            entetes = {}
            for mot in mots:
                if mot['text'].upper() in ('DEBIT', 'CREDIT', 'RUNNING', 'BALANCE'):
                    entetes.setdefault(mot['text'].upper(), mot)
            if not all(nom in entetes for nom in ('DEBIT', 'CREDIT', 'RUNNING', 'BALANCE')):
                raise ValueError('Colonnes débit et crédit introuvables')
            debit = entetes['DEBIT']['x1']
            credit = entetes['CREDIT']['x1']
            solde = entetes['BALANCE']['x1']
            limite_credit = (debit + credit) / 2
            limite_solde = (credit + solde) / 2
            bas_entete = max(mot['bottom'] for mot in entetes.values())
            for mot in mots:
                match = MONTANT.fullmatch(mot['text'])
                if not match or mot['top'] < bas_entete:
                    continue
                x = mot['x1']
                if x >= limite_solde:
                    continue
                signe = 1 if x >= limite_credit else -1
                resultat.append((Decimal(match.group(1).replace(',', '')), signe))
    return resultat


def lire_transactions(fichier):
    texte = ' '.join(lignes_pdf(fichier))
    dates = list(DATE.finditer(texte))
    transactions, anomalies = [], []
    for i, date in enumerate(dates):
        fin = dates[i + 1].start() if i + 1 < len(dates) else len(texte)
        bloc = texte[date.end():fin].strip()
        montants = list(MONTANT.finditer(bloc))
        if not montants:
            anomalies.append(f'{fichier.name} : montant introuvable pour {date.group(0)}')
            continue
        description = re.sub(r'\s+', ' ', bloc[:montants[0].start()]).strip()
        if not description:
            anomalies.append(f'{fichier.name} : description introuvable pour {date.group(0)}')
            continue
        transactions.append({
            'date': f'{date.group(1).title()} {date.group(2)}, {date.group(3)}',
            'description': description,
            'montant': Decimal(montants[0].group(1).replace(',', '')),
            'categorie': categorie(description),
            'fichier': fichier.name,
        })
    if not dates:
        anomalies.append(f'{fichier.name} : aucune date de transaction trouvée')
    montants = montants_et_sens(fichier)
    if len(montants) != len(transactions):
        raise ValueError(f'{len(transactions)} transactions et {len(montants)} montants dans les colonnes débit/crédit : vérification nécessaire')
    for transaction, (montant, signe) in zip(transactions, montants):
        if transaction['montant'] != montant:
            raise ValueError(f"Montant incohérent le {transaction['date']} : vérification nécessaire")
        transaction['montant'] *= signe
    return transactions, anomalies


def analyser(dossier, afficher_details=False):
    dossier = Path(dossier).expanduser()
    if not dossier.is_dir():
        raise ValueError(f'Dossier introuvable : {dossier}')
    fichiers = sorted(f for f in dossier.iterdir() if f.is_file() and f.suffix.lower() == '.pdf')
    if not fichiers:
        raise ValueError(f'Aucun PDF trouvé dans {dossier}')
    groupes = defaultdict(list)
    anomalies = []
    for fichier in fichiers:
        print(f'Analyse : {fichier.name}', file=sys.stderr)
        try:
            transactions, erreurs = lire_transactions(fichier)
            anomalies.extend(erreurs)
            for transaction in transactions:
                groupes[transaction['categorie']].append(transaction)
        except Exception as erreur:
            anomalies.append(f'{fichier.name} : lecture impossible ({erreur})')
            
    # Affichage détaillé uniquement si --details est activé
    if afficher_details:
        for nom, transactions in sorted(groupes.items()):
            print(f'\n{nom.upper()}')
            for t in transactions:
                print(f"  {t['date']} | {t['montant']:+,.2f} $ | {t['description']} | {t['fichier']}")
            print(f"  Nombre : {len(transactions)} ; total des montants affichés : {sum((t['montant'] for t in transactions), Decimal(0)):+,.2f} $")

    # Affichage du récapitulatif (toujours affiché)
    print('\nRÉCAPITULATIF')
    for nom, transactions in sorted(groupes.items()):
        total = sum((t['montant'] for t in transactions), Decimal(0))
        montant = f'{total:+,.2f}'.replace(',', ' ').replace('.', ',')
        print(f'  {nom} : {montant} $')

    if anomalies:
        print('\nÀ VÉRIFIER :', file=sys.stderr)
        for anomalie in anomalies:
            print(f'  - {anomalie}', file=sys.stderr)
            
    return groupes, anomalies


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Classe les transactions des relevés PDF CIBC.')
    parser.add_argument('dossier', nargs='?', default="CIBC",
                        help='Nom du dossier Google Drive ou chemin local')
    parser.add_argument('--details', action='store_true',
                        help='Afficher le détail de chaque transaction')
    args = parser.parse_args()
    
    try:
        dossier_path = Path(args.dossier)
        
        # Si le dossier existe déjà localement, on l'utilise directement (contourne Google Drive)
        if dossier_path.is_dir():
            dossier_cible = dossier_path
        else:
            # Sinon, c'est un dossier Google Drive, on le télécharge
            print(f"Téléchargement du dossier '{args.dossier}' depuis Google Drive...", file=sys.stderr)
            dossier_cible = telecharger_dossier_drive(args.dossier)

        _, anomalies = analyser(dossier_cible, afficher_details=args.details)
        if anomalies:
            sys.exit(1)
            
    except Exception as erreur:
        print(f'Erreur : {erreur}', file=sys.stderr)
        sys.exit(1)
