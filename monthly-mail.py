#!/usr/bin/env python3

import argparse
import calendar
import csv
import json
from collections import deque
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


CONFIG_PATH = Path("config.json")
CSV_PATH = Path("accounting.csv")
OUTPUT_DIR = Path("courriels")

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


def make_email(unit, info, transactions, month, syndicat):
    current_balance = parse_amount(info["solde_courant"])

    contributions = [
        transaction for transaction in transactions
        if is_monthly_contribution(transaction, month)
    ]

    if len(contributions) != 1:
        raise ValueError(
            f"Unité {unit} : une seule cotisation mensuelle positive est "
            f"attendue pour {month:%Y-%m}, mais {len(contributions)} "
            "ont été trouvées."
        )

    contribution = contributions[0]
    total_in_csv = sum(
        (transaction["amount"] for transaction in transactions),
        ZERO,
    )
    opening_balance = current_balance - total_in_csv

    # Solde immédiatement avant la cotisation, même si d'autres opérations
    # ont été enregistrées plus tard dans le mois.
    contribution_index = transactions.index(contribution)
    balance_before = opening_balance + sum(
        (item["amount"] for item in transactions[:contribution_index]),
        ZERO,
    )
    balance_after = balance_before + contribution["amount"]

    month_label = f"{MONTH_NAMES[month.month - 1]} {month.year}"
    recipients = info.get("email", [])
    if isinstance(recipients, str):
        recipients = [recipients]

    lines = [
        f"À : {', '.join(recipients)}",
        f"Objet : Cotisation de {month_label} — unité {unit}",
        "",
        "Bonjour,",
        "",
        f"La cotisation de {month_label} pour l'unité {unit} "
        f"est de {money(contribution['amount'])}.",
        "",
    ]

    if current_balance <= ZERO:
        if balance_before < ZERO:
            lines.append(
                f"Votre crédit avant cette cotisation était de "
                f"{money(-balance_before)}."
            )

        if balance_after < ZERO:
            lines.append(
                f"Après l'ajout de la cotisation, votre crédit était de "
                f"{money(-balance_after)}."
            )
        elif balance_after == ZERO:
            lines.append(
                "Après l'ajout de la cotisation, votre solde était de 0,00 $."
            )
        else:
            lines.append(
                f"Après l'ajout de la cotisation, votre solde à payer était "
                f"de {money(balance_after)}."
            )

        # D'autres opérations peuvent avoir été enregistrées après la cotisation.
        if current_balance != balance_after:
            lines.append(
                "D'autres opérations ont ensuite été enregistrées sur votre compte."
            )

        lines.append("")
        lines.append("Aucun paiement n'est requis actuellement.")

        if current_balance < ZERO:
            lines.append(f"Votre crédit actuel est de {money(-current_balance)}.")
        else:
            lines.append("Votre solde actuel est de 0,00 $.")

    else:
        debts, credit = outstanding_items(transactions, opening_balance)

        calculated_balance = sum(
            (item["remaining"] for item in debts),
            ZERO,
        ) - credit

        if calculated_balance != current_balance:
            raise ValueError(
                f"Unité {unit} : le détail calculé ne correspond pas "
                "au solde courant."
            )

        lines.append("Voici le détail du montant à payer :")
        lines.append("")

        for debt in debts:
            lines.append(
                f"- {debt['description']} : {money(debt['remaining'])}"
            )

        lines.extend([
            "",
            f"Total à payer : {money(current_balance)}.",
        ])

        if opening_balance > ZERO:
            lines.extend([
                "",
                "Le détail du solde antérieur ne figure pas dans "
                "l'historique disponible.",
            ])

    lines.extend([
        "",
        "Merci,",
        syndicat,
        "",
    ])

    return "\n".join(lines)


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

    syndicat = config.get("syndicat", "Le syndicat")
    emails = {}

    # Prépare tous les courriels avant d'écrire les fichiers : une erreur
    # dans une unité ne laisse pas un lot partiellement généré.
    for unit, info in units.items():
        unit_transactions = [
            item for item in transactions if item["unit"] == unit
        ]
        emails[unit] = make_email(
            unit, info, unit_transactions, month, syndicat
        )

    OUTPUT_DIR.mkdir(exist_ok=True)

    for unit, email in emails.items():
        output_path = OUTPUT_DIR / f"{month:%Y-%m}-unite-{unit}.txt"
        output_path.write_text(email, encoding="utf-8")
        print(f"Courriel préparé : {output_path}")


if __name__ == "__main__":
    main()
