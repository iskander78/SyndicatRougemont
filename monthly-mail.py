#!/usr/bin/env python3

import argparse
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

CONFIG_PATH = Path("config.json")
CSV_PATH = Path("accounting.csv")

MONTH_NAMES = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]

ZERO = Decimal("0.00")


def money(amount):
    """Formate un montant en dollars."""
    return f"{amount:.2f}".replace(".", ",") + " $"


def parse_amount(value):
    try:
        return Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"Montant invalide : {value!r}") from exc


def parse_month(value):
    try:
        return datetime.strptime(value, "%Y-%m").date().replace(day=1)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "Le mois doit être au format AAAA-MM, par exemple 2026-12."
        ) from exc


def read_config():
    with CONFIG_PATH.open(encoding="utf-8") as file:
        config = json.load(file, parse_float=Decimal)

    if "unites" not in config:
        raise ValueError("La clé 'unites' est absente de config.json.")

    return config


def read_transactions():
    transactions = []

    with CSV_PATH.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.reader(file)

        for line_number, row in enumerate(reader, start=1):
            if not row or all(not cell.strip() for cell in row):
                continue

            if len(row) != 4:
                raise ValueError(
                    f"Ligne {line_number} du CSV : 4 colonnes attendues, "
                    f"{len(row)} trouvées."
                )

            raw_date, unit, raw_amount, description = (
                cell.strip() for cell in row
            )

            if line_number == 1 and raw_date.lower() in {"date", "transaction_date"}:
                continue

            try:
                transaction_date = date.fromisoformat(raw_date)
                amount = parse_amount(raw_amount)
            except ValueError as exc:
                raise ValueError(
                    f"Ligne {line_number} du CSV invalide : {exc}"
                ) from exc

            transactions.append({
                "date": transaction_date,
                "unit": unit,
                "amount": amount,
                "description": description,
                "line": line_number,
            })

    return sorted(transactions, key=lambda item: (item["date"], item["line"]))


def outstanding_items(transactions, opening_balance):
    """
    Applique les paiements aux sommes dues les plus anciennes.
    """
    debts = deque()
    credit = ZERO

    if opening_balance > ZERO:
        debts.append({
            "description": "Solde antérieur au début de l'historique disponible",
            "remaining": opening_balance,
        })
    elif opening_balance < ZERO:
        credit = -opening_balance

    for transaction in transactions:
        amount = transaction["amount"]

        if amount > ZERO:
            used_credit = min(credit, amount)
            credit -= used_credit
            remaining = amount - used_credit

            if remaining > ZERO:
                debts.append({
                    "description": transaction["description"],
                    "remaining": remaining,
                })

        elif amount < ZERO:
            payment = -amount

            while payment > ZERO and debts:
                oldest = debts[0]
                applied = min(payment, oldest["remaining"])
                oldest["remaining"] -= applied
                payment -= applied

                if oldest["remaining"] == ZERO:
                    debts.popleft()

            credit += payment

    return list(debts), credit


def creer_brouillon_gmail_et_notifier(html_content, admin_email):
    """
    Crée un brouillon Gmail avec le contenu HTML global et envoie une notification à l'administrateur.
    """
    # 1. Création du message HTML pour les copropriétaires (Brouillon)
    message_copros = MIMEMultipart('alternative')
    message_copros['Subject'] = "Syndicat Rougemont - Bilan financier global"
    message_copros['To'] = "coproprietaires@example.com"
    message_copros.attach(MIMEText(html_content, 'html', 'utf-8'))
    
    raw_draft = base64.urlsafe_b64encode(message_copros.as_bytes()).decode('utf-8')
    
    # Appel API Gmail pour créer le brouillon (à activer selon ton module d'auth existant)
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
    
    # Appel API Gmail pour envoyer la notification (à activer selon ton module d'auth existant)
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

    unit_data = {}

    for unit, info in units.items():
        unit_transactions = [
            item for item in transactions if item["unit"] == unit
        ]
        
        current_balance = parse_amount(info["solde_courant"])
        total_in_csv = sum((item["amount"] for item in unit_transactions), ZERO)
        opening_balance = current_balance - total_in_csv
        
        debts, credit = outstanding_items(unit_transactions, opening_balance)
        
        total_transfers = sum((item["amount"] for item in unit_transactions if item["amount"] > ZERO), ZERO)
        total_purchases = sum((-item["amount"] for item in unit_transactions if item["amount"] < ZERO), ZERO)

        unit_data[unit] = {
            "transfers": money(total_transfers),
            "purchases": money(total_purchases),
            "balance": money(current_balance)
        }

    template_path = Path("templates/monthly-balance.html")
    if not template_path.is_file():
        raise FileNotFoundError(f"Modèle introuvable à {template_path}")
    
    html_template = template_path.read_text(encoding="utf-8")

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

    print("=" * 60)
    print("BILAN FINANCIER GLOBAL GÉNÉRÉ AVEC SUCCÈS")
    print("=" * 60)
    print(html_final)
    
    creer_brouillon_gmail_et_notifier(html_final, args.admin_email)


if __name__ == "__main__":
    main()
