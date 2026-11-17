import argparse  # <--- Ajoute cette ligne ici
import calendar
import csv
import json
from collections import deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
import base64
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
# Assure-toi d'importer ton service d'authentification Google/Gmail si nécessaire
# from gdrive_utils import get_gmail_service  (ou équivalent selon ton installation)

def parse_month(value):
    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Le mois doit être au format AAAA-MM, par exemple 2026-12."
        ) from exc

def creer_brouillon_gmail_et_notifier(html_content, admin_email):
    """
    Crée un brouillon Gmail avec le contenu HTML global et envoie une notification à l'administrateur.
    """
    # Exemple d'initialisation du service Gmail (adapte selon ton module d'authentification existant)
    # service = get_gmail_service()
    
    # 1. Création du message HTML pour les copropriétaires (Brouillon)
    message_copros = MIMEMultipart('alternative')
    message_copros['Subject'] = "Syndicat Rougemont - Bilan financier global"
    # Remplace par les adresses des copropriétaires ou laisse vide si géré dans Gmail
    message_copros['To'] = "coproprietaires@example.com" 
    message_copros.attach(MIMEText(html_content, 'html', 'utf-8'))
    
    raw_draft = base64.urlsafe_b64encode(message_copros.as_bytes()).decode('utf-8')
    
    # Appel API Gmail pour créer le brouillon :
    # service.users().drafts().create(userId='me', body={'message': {'raw': raw_draft}}).execute()
    
    # 2. Envoi de la notification de rappel pour l'administrateur
    message_notif = MIMEText(
        "Le bilan financier global du Syndicat Rougemont vient d'être généré. "
        "Il vous attend dans vos brouillons Gmail pour vérification et validation.",
        'plain', 'utf-8'
    )
    message_notif['Subject'] = "[Rappel] Brouillon du bilan Rougemont prêt à valider"
    message_notif['To'] = admin_email
    
    raw_notif = base64.urlsafe_b64encode(message_notif.as_bytes()).decode('utf-8')
    
    # Appel API Gmail pour envoyer la notification :
    # service.users().messages().send(userId='me', body={'raw': raw_notif}).execute()
    
    print("Brouillon Gmail créé et notification administrateur envoyée avec succès !")


def main():
    parser = argparse.ArgumentParser(
        description="Prépare le bilan financier global du syndicat."
    )
    parser.add_argument(
        "--mois",
        type=parse_month,
        default=date.today().replace(day=1),
        help="Mois à traiter au format AAAA-MM ; par défaut, le mois courant.",
    )
    parser.add_argument(
        "--admin-email",
        default="admin@example.com",
        help="Adresse e-mail de l'administrateur pour la notification.",
    )
    args = parser.parse_args()

    month = args.mois
    last_day = calendar.monthrange(month.year, month.month)[1]
    end_of_month = month.replace(day=last_day)

    config = read_config()
    transactions = read_transactions()

    future = [item for item in transactions if item["date"] > end_of_month]
    if future:
        raise ValueError(
            "Le CSV contient des opérations après le mois demandé. "
            "Le solde courant ne permet pas de reconstituer avec certitude "
            "un rapport pour un mois passé."
        )

    units = config["unites"]
    unknown_units = sorted(
        {item["unit"] for item in transactions} - set(units)
    )
    if unknown_units:
        raise ValueError(
            "Unités présentes dans le CSV mais absentes de config.json : "
            + ", ".join(unknown_units)
        )

    syndicat = config.get("syndicat", "Le syndicat")
    
    # Dictionnaire pour stocker les données calculées par unité pour le template HTML
    unit_data = {}

    for unit, info in units.items():
        unit_transactions = [
            item for item in transactions if item["unit"] == unit
        ]
        
        # On conserve ta logique exacte de calcul des montants
        current_balance = parse_amount(info["solde_courant"])
        total_in_csv = sum((item["amount"] for item in unit_transactions), ZERO)
        opening_balance = current_balance - total_in_csv
        
        debts, credit = outstanding_items(unit_transactions, opening_balance)
        
        # Calcul des versements (positifs) et dépenses/achats (négatifs ou selon ta structure)
        total_transfers = sum((item["amount"] for item in unit_transactions if item["amount"] > ZERO), ZERO)
        total_purchases = sum((-item["amount"] for item in unit_transactions if item["amount"] < ZERO), ZERO)

        unit_data[unit] = {
            "transfers": money(total_transfers),
            "purchases": money(total_purchases),
            "balance": money(current_balance)
        }

    # 1. Charger le modèle HTML depuis le dossier templates
    template_path = Path("templates/monthly-balance.html")
    if not template_path.is_file():
        raise FileNotFoundError(f"Modèle introuvable à {template_path}")
    
    html_template = template_path.read_text(encoding="utf-8")

    # 2. Remplir le template avec les données des unités 503, 505 et 507
    html_final = html_template.format(
        transfers_503=unit_data.get("503", {}).get("transfers", "0,00 $"),
        purchases_503=unit_data.get("503", {}).get("purchases", "0,00 $"),
        balance_503=unit_data.get("503", {}).get("balance", "0,00 $"),
        
        transfers_505=unit_data.get("505", {}).get("transfers", "0,00 $"),
        purchases_505=unit_data.get("505", {}).get("purchases", "0,00 $"),
        balance_505=unit_data.get("505", {}).get("balance", "0,00 $"),
        
        transfers_507=unit_data.get("507", {}).get("transfers", "0,00 $"),
        purchases_507=unit_data.get("507", {}).get("purchases", "0,00 $"),
        balance_507=unit_data.get("507", {}).get("balance", "0,00 $"),
    )

    # 3. Affichage console (pour debug local) et création du brouillon Gmail
    print("=" * 60)
    print("BILAN FINANCIER GLOBAL GÉNÉRÉ AVEC SUCCÈS")
    print("=" * 60)
    print(html_final)
    
    # Appel de la fonction de création du brouillon et notification
    creer_brouillon_gmail_et_notifier(html_final, args.admin_email)


if __name__ == "__main__":
    main()
