#!/usr/bin/env python3

import argparse
import calendar
import csv
import json
import os
from html import escape
from collections import deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from gmail_drafts import create_html_draft


CONFIG_PATH = Path("config.json")
CSV_PATH = Path("accounting.csv")
MAIL_TEMPLATE = Path("templates/monthly-balance.html")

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

            # Accepte aussi un en-tête éventuel.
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

    # L'ordre du fichier départage les opérations du même jour.
    return sorted(transactions, key=lambda item: (item["date"], item["line"]))


def is_monthly_contribution(transaction, month):
    return (
        transaction["date"].year == month.year
        and transaction["date"].month == month.month
        and transaction["description"].casefold().startswith(
            "cotisation mensuelle"
        )
        and transaction["amount"] > ZERO
    )


def outstanding_items(transactions, opening_balance):
    """
    Applique les paiements aux sommes dues les plus anciennes.

    Le solde initial est déduit du solde courant et des opérations du CSV.
    S'il est positif, son origine précise n'est pas connue.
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


def make_unit_block(unit, info, transactions, month):
    current_balance = parse_amount(info["solde_courant"])
    contribution_amount = parse_amount(info["montant_mensuel_du"])
    contributions = [
        transaction for transaction in transactions
        if is_monthly_contribution(transaction, month)
    ]
    if len(contributions) != 1:
        raise ValueError(
            f"Unité {unit} : une seule cotisation mensuelle positive est "
            f"attendue pour {month:%Y-%m}, mais {len(contributions)} ont été trouvées."
        )
    contribution = contributions[0]
    if contribution["amount"] != contribution_amount:
        raise ValueError(
            f"Unité {unit} : la cotisation du CSV ne correspond pas à config.json."
        )
    index = transactions.index(contribution)
    # Le solde courant inclut toutes les transactions du CSV.
    balance_before = current_balance - sum(
        (item["amount"] for item in transactions[index:]), ZERO
    )
    if balance_before < ZERO:
        previous_label = "Crédit disponible précédent :"
        previous_value = money(-balance_before)
    else:
        previous_label = "Solde précédent :"
        previous_value = money(balance_before)
    total = money(max(current_balance, ZERO))
    if current_balance < ZERO:
        total += f" (crédit disponible : {money(-current_balance)})"
    return f'''<div class="unit-box">
  <h3>Unité {escape(str(unit))}</h3>
  <div class="row"><span>{previous_label}</span><span><strong>{previous_value}</strong></span></div>
  <div class="row"><span>Cotisation du mois :</span><span><strong>{money(contribution_amount)}</strong></span></div>
  <div class="row total"><span>Solde à payer :</span><span>{total}</span></div>
</div>'''


def main():
    parser = argparse.ArgumentParser(
        description="Prépare les courriels de cotisation mensuelle."
    )
    parser.add_argument(
        "--mois",
        type=parse_month,
        default=date.today().replace(day=1),
        help="Mois à traiter au format AAAA-MM ; par défaut, le mois courant.",
    )
    args = parser.parse_args()

    month = args.mois
    last_day = calendar.monthrange(month.year, month.month)[1]
    end_of_month = month.replace(day=last_day)

    config = read_config()
    transactions = read_transactions()

    # solde_courant représente le solde actuel. On refuse de produire un
    # rapport historique si le CSV contient déjà des opérations ultérieures.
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

    blocks = []
    for unit, info in units.items():
        unit_transactions = [
            item for item in transactions if item["unit"] == unit
        ]
        blocks.append(make_unit_block(unit, info, unit_transactions, month))

    template = MAIL_TEMPLATE.read_text(encoding="utf-8")
    placeholder = "{units_html_blocks}"
    if template.count(placeholder) != 1:
        raise ValueError("Le gabarit doit contenir exactement un {units_html_blocks}.")
    # Le gabarit fourni utilise des accolades doubles dans son CSS.
    html = template.replace("{{", "{").replace("}}", "}")
    html = html.replace(placeholder, "\n".join(blocks))
    
    Path("bilan.html").write_text(html, encoding="utf-8")

    if os.environ.get("GMAIL_REFRESH_TOKEN"):
      destinataires = [
          info["email"] for info in units.values() if info.get("email")
      ]
      draft_id = create_html_draft(
          html_content=html,
          subject=f"Syndicat Rougemont - Bilan financier ({month})",
          to_emails=destinataires,
      )
      print(f"Brouillon Gmail créé (ID : {draft_id})")
    else:
      print("GMAIL_REFRESH_TOKEN absent : brouillon Gmail ignoré.")

    print("Bilan généré : bilan.html")


if __name__ == "__main__":
    main()
