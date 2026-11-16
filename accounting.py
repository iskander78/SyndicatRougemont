#!/usr/bin/env python3
import json
import csv
import os
import sys
from datetime import datetime

CONFIG_FILE = "config.json"
JOURNAL_FILE = "accounting.csv"

def load_config():
    if not os.path.exists(CONFIG_FILE):
        print(f"Error: {CONFIG_FILE} not found.")
        sys.exit(1)
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_config(config):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)

def record_transaction(date_str, unit, amount, comment):
    config = load_config()
    
    if unit not in config["unites"]:
        print(f"Error: Unit {unit} does not exist in configuration.")
        sys.exit(1)

    # Append to CSV journal (Immutable ledger)
    file_exists = os.path.exists(JOURNAL_FILE)
    with open(JOURNAL_FILE, mode="a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if not file_exists:
            writer.writerow(["Date", "Unit", "Amount", "Comment"])
        writer.writerow([date_str, unit, f"{amount:.2f}", comment])

    # Update running balance in config.json
    config["unites"][unit]["solde_courant"] += amount
    save_config(config)

    print(f"Success: Transaction recorded for unit {unit}.")
    print(f"Amount: {amount:+.2f} $ | Comment: {comment}")
    print(f"New current balance for unit {unit}: {config['unites'][unit]['solde_courant']:.2f} $")

def generate_monthly_dues(date_str=None):
    # Génère automatiquement les cotisations du mois (négatif car c'est une charge due)
    config = load_config()
    
    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")
    
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        print(f"Error: Invalid date format '{date_str}'. Use YYYY-MM-DD.")
        sys.exit(1)
        
    month_name = dt.strftime("%B %Y")
    
    print(f"--- GENERATING MONTHLY DUES FOR {month_name} (Date: {date_str}) ---")
    
    for unit, details in config["unites"].items():
        # On met un signe MOINS (-) ici pour que la cotisation réduise le solde (crée la dette/charge)
        monthly_amount = -abs(details["montant_mensuel_du"])
        comment = f"Cotisation mensuelle {month_name}"
        record_transaction(date_str, unit, monthly_amount, comment)

if __name__ == "__main__":
    # Cas 1 : Lancement automatique mensuel -> python3 accounting.py --monthly [YYYY-MM-DD optionnel]
    if sys.argv[1] == "--monthly":
        date_arg = sys.argv[2] if len(sys.argv) > 2 else None
        generate_monthly_dues(date_arg)

    # Cas 2 : Lancement avec arguments précis -> python3 accounting.py YYYY-MM-DD UNIT AMOUNT "COMMENT"
    elif len(sys.argv) == 5:
        date_arg = sys.argv[1]
        unit_arg = sys.argv[2]
        try:
            amount_arg = float(sys.argv[3].replace(',', '.'))
        except ValueError:
            print("Error: Amount must be a valid number.")
            sys.exit(1)
        comment_arg = sys.argv[4]
        
        record_transaction(date_arg, unit_arg, amount_arg, comment_arg)
        
    # Cas 3 : Mode interactif
    else:
        print("--- SYNDICAT ROUGEMONT : ACCOUNTING ENTRY ---")
        default_date = datetime.now().strftime("%Y-%m-%d")
        date_input = input(f"Date [YYYY-MM-DD] (default {default_date}) : ").strip() or default_date
        
        unit_input = input("Unit (503, 505, 507) : ").strip()
        
        try:
            amount_input = input("Amount in $ (e.g., 300.00 pour un virement ou -144.00 pour une charge) : ").strip()
            amount = float(amount_input.replace(',', '.'))
        except ValueError:
            print("Error: Invalid amount.")
            sys.exit(1)
            
        comment_input = input("Comment / Description : ").strip()
        
        record_transaction(date_input, unit_input, amount, comment_input)
