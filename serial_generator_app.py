#!/usr/bin/env python3
"""
Serial Generator Desktop App (complete)
- Save as: serial_generator_app.py
- Run: python3 serial_generator_app.py

Features:
- Add products & subtypes
- Bulk import products+subtypes from CSV (format: Product, Subtype1, Subtype2, ...)
- Generate unique serials: PREF-PREF-YYYYMMDDHHMMSS-SEQ
- Search/filter serial history by product, subtype, date
- Export serials by date (CSV)
- Auto-backup (zipped) on close and before destructive actions
- Restore from backup (zip)
- Delete Product: removes product and its subtypes but retains all generated serials
- Deleted products are logged in 'deleted_products' table; viewable in-app
"""

import sys
import os
import shutil
import sqlite3
import csv
import zipfile
import re
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

# ---------------------- BASE_DIR patch (important for exe builds) ----------------------
if getattr(sys, "frozen", False):
    # running as bundled exe
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DB_FILE = os.path.join(BASE_DIR, "serial_generator_app.db")
BACKUP_DIR = os.path.join(BASE_DIR, "backups")

# ----------------------- Database & Helper functions -----------------------
def init_db():
    """Create required tables including deleted_products for logging removals."""
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''PRAGMA foreign_keys = OFF''')
    c.execute('''CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL
                 )''')
    c.execute('''CREATE TABLE IF NOT EXISTS subtypes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    UNIQUE(product_id, name)
                 )''')
    c.execute('''CREATE TABLE IF NOT EXISTS serials (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    product_id INTEGER,
                    subtype_id INTEGER,
                    serial TEXT UNIQUE NOT NULL,
                    created_at TEXT NOT NULL
                 )''')
    c.execute('''CREATE TABLE IF NOT EXISTS deleted_products (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    original_product_id INTEGER,
                    product_name TEXT NOT NULL,
                    deleted_at TEXT NOT NULL
                 )''')
    conn.commit()
    conn.close()


def get_products():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT name FROM products ORDER BY name')
    rows = [r[0] for r in c.fetchall()]
    conn.close()
    return rows


def get_subtypes(product_name):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
        SELECT s.name
        FROM subtypes s
        JOIN products p ON s.product_id = p.id
        WHERE p.name = ?
        ORDER BY s.name
    ''', (product_name,))
    rows = [r[0] for r in c.fetchall()]
    conn.close()
    return rows


def add_product(name):
    name = (name or "").strip()
    if not name:
        return
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    try:
        c.execute('INSERT INTO products (name) VALUES (?)', (name,))
        conn.commit()
    except sqlite3.IntegrityError:
        # already exists
        pass
    conn.close()


def add_subtype(product_name, subtype_name):
    product_name = (product_name or "").strip()
    subtype_name = (subtype_name or "").strip()
    if not product_name or not subtype_name:
        return
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT id FROM products WHERE name = ?', (product_name,))
    row = c.fetchone()
    if not row:
        conn.close()
        return
    product_id = row[0]
    try:
        c.execute('INSERT INTO subtypes (product_id, name) VALUES (?, ?)', (product_id, subtype_name))
        conn.commit()
    except sqlite3.IntegrityError:
        pass
    conn.close()


def bulk_import_products(csv_path):
    """CSV format: Product, Subtype1, Subtype2, ...
    Each row corresponds to one product and its subtypes."""
    if not csv_path:
        return
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            product = row[0].strip()
            if not product:
                continue
            add_product(product)
            for subtype in row[1:]:
                if subtype and subtype.strip():
                    add_subtype(product, subtype.strip())


def _prefix(s, length=3):
    s = (s or "").strip()
    cleaned = "".join(ch for ch in s if ch.isalnum())
    if not cleaned:
        cleaned = (s or "UNK")
    pref = cleaned[:length].upper()
    return pref.ljust(length, "X")


def generate_unique_serial(product_name, subtype_name, seq_width=3):
    """Generate unique serial, store it, and return the serial string.

    Format: PROD-SUB-YYYYMMDDHHMMSS-SEQ
    """
    if not product_name or not subtype_name:
        raise ValueError("product and subtype required")
    pref_p = _prefix(product_name, 3)
    pref_s = _prefix(subtype_name, 3)
    ts_str = datetime.now().strftime("%Y%m%d%H%M%S")
    base = f"{pref_p}-{pref_s}-{ts_str}"

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # find latest seq
    c.execute("SELECT serial FROM serials WHERE serial LIKE ? ORDER BY serial DESC LIMIT 1", (base + "%",))
    row = c.fetchone()
    if row:
        m = re.search(r"-(\d+)$", row[0])
        seq = int(m.group(1)) + 1 if m else 1
    else:
        seq = 1

    attempts = 0
    while attempts < 500:
        serial = f"{base}-{str(seq).zfill(seq_width)}"
        try:
            # Insert using product_id and subtype_id looked up from names (they may become NULL later if product deleted)
            c.execute(
                """
                INSERT INTO serials (product_id, subtype_id, serial, created_at)
                VALUES (
                    (SELECT id FROM products WHERE name = ?),
                    (SELECT id FROM subtypes WHERE name = ? AND product_id = (SELECT id FROM products WHERE name = ?)),
                    ?, ?
                )
                """,
                (product_name, subtype_name, product_name, serial, datetime.now().isoformat()),
            )
            conn.commit()
            conn.close()
            return serial
        except sqlite3.IntegrityError:
            seq += 1
            attempts += 1

    conn.close()
    raise RuntimeError("Failed to generate a unique serial after many attempts")


def search_serials(product_filter, subtype_filter, date_filter):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    q = """
        SELECT p.name, s.name, se.serial, se.created_at
        FROM serials se
        LEFT JOIN products p ON se.product_id = p.id
        LEFT JOIN subtypes s ON se.subtype_id = s.id
        WHERE 1=1
    """
    params = []
    if product_filter:
        q += " AND (p.name LIKE ? OR se.serial LIKE ?)"
        params.append(f"%{product_filter}%")
        params.append(f"%{product_filter}%")
    if subtype_filter:
        q += " AND (s.name LIKE ?)"
        params.append(f"%{subtype_filter}%")
    if date_filter:
        q += " AND date(se.created_at) = ?"
        params.append(date_filter)
    q += " ORDER BY se.created_at DESC"
    c.execute(q, params)
    rows = c.fetchall()
    conn.close()
    return rows


def export_serials_by_date(date_str, save_path):
    rows = search_serials("", "", date_str)
    with open(save_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Product", "Subtype", "Serial", "Created At"])
        for r in rows:
            writer.writerow(r)


# ----------------------- Backup / Restore -----------------------
def ensure_backup_dir():
    if not os.path.exists(BACKUP_DIR):
        os.makedirs(BACKUP_DIR, exist_ok=True)


def auto_backup():
    """Create a timestamped .db backup and compress it to .zip in BACKUP_DIR."""
    ensure_backup_dir()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_db = os.path.join(BACKUP_DIR, f"serial_generator_backup_{timestamp}.db")
    if os.path.exists(DB_FILE):
        shutil.copy(DB_FILE, backup_db)
        zip_path = backup_db + ".zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(backup_db, os.path.basename(backup_db))
        try:
            os.remove(backup_db)
        except Exception:
            pass


def restore_backup_dialog(parent):
    """Allow user to pick a .zip backup and restore it (current DB auto-backed up first)."""
    ensure_backup_dir()
    zip_path = filedialog.askopenfilename(
        title="Select Backup Zip", filetypes=[("Zip Files", "*.zip")], initialdir=BACKUP_DIR
    )
    if not zip_path:
        return False
    # backup current DB first
    try:
        auto_backup()
    except Exception as be:
        if not messagebox.askyesno("Backup Failed", f"Auto-backup failed: {be}\nProceed with restore anyway?"):
            return False

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        db_name = None
        for n in names:
            if n.endswith(".db"):
                db_name = n
                break
        if not db_name:
            messagebox.showerror("Invalid Backup", "No .db file found inside the selected zip.")
            return False
        # extract into backups dir and copy
        zf.extract(db_name, BACKUP_DIR)
        extracted_path = os.path.join(BACKUP_DIR, db_name)
        try:
            shutil.copy(extracted_path, DB_FILE)
        finally:
            try:
                os.remove(extracted_path)
            except Exception:
                pass
    return True


# ----------------------- Application UI -----------------------
class SerialApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Serial Generator App")
        self.root.geometry("980x640")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # UI variables
        self.product_var = tk.StringVar()
        self.subtype_var = tk.StringVar()
        self.search_product = tk.StringVar()
        self.search_subtype = tk.StringVar()
        self.search_date = tk.StringVar()

        # Build UI
        self.create_widgets()
        self.refresh_products()
        self.refresh_history()

    def create_widgets(self):
        frm_top = ttk.Frame(self.root, padding=8)
        frm_top.pack(fill="x")

        ttk.Label(frm_top, text="Product:").grid(row=0, column=0, padx=4, pady=6, sticky="w")
        self.cmb_product = ttk.Combobox(frm_top, textvariable=self.product_var, state="readonly", width=28)
        self.cmb_product.grid(row=0, column=1, padx=4)
        self.cmb_product.bind("<<ComboboxSelected>>", lambda e: self.refresh_subtypes())

        ttk.Label(frm_top, text="Subtype:").grid(row=0, column=2, padx=4, sticky="w")
        self.cmb_subtype = ttk.Combobox(frm_top, textvariable=self.subtype_var, state="readonly", width=28)
        self.cmb_subtype.grid(row=0, column=3, padx=4)

        ttk.Button(frm_top, text="Generate Serial", command=self.on_generate_serial).grid(row=0, column=4, padx=6)
        ttk.Button(frm_top, text="Bulk Import CSV", command=self.on_bulk_import).grid(row=0, column=5, padx=6)
        ttk.Button(frm_top, text="Restore Backup", command=self.on_restore_backup).grid(row=0, column=6, padx=6)
        ttk.Button(frm_top, text="Delete Product", command=self.on_delete_product).grid(row=0, column=7, padx=6)
        ttk.Button(frm_top, text="Deleted Products", command=self.view_deleted_products).grid(row=0, column=8, padx=6)

        # Search / filter frame
        frm_search = ttk.LabelFrame(self.root, text="Search / Filter", padding=8)
        frm_search.pack(fill="x", padx=8, pady=6)

        ttk.Label(frm_search, text="Product:").grid(row=0, column=0, padx=4, sticky="w")
        ttk.Entry(frm_search, textvariable=self.search_product, width=22).grid(row=0, column=1, padx=4)

        ttk.Label(frm_search, text="Subtype:").grid(row=0, column=2, padx=4, sticky="w")
        ttk.Entry(frm_search, textvariable=self.search_subtype, width=22).grid(row=0, column=3, padx=4)

        ttk.Label(frm_search, text="Date (YYYY-MM-DD):").grid(row=0, column=4, padx=4, sticky="w")
        ttk.Entry(frm_search, textvariable=self.search_date, width=14).grid(row=0, column=5, padx=4)

        ttk.Button(frm_search, text="Apply Filter", command=self.refresh_history).grid(row=0, column=6, padx=6)
        ttk.Button(frm_search, text="Export By Date", command=self.on_export_by_date).grid(row=0, column=7, padx=6)

        # History / treeview
        frm_hist = ttk.Frame(self.root, padding=8)
        frm_hist.pack(fill="both", expand=True, padx=8, pady=6)

        cols = ("Product", "Subtype", "Serial", "Created At")
        self.tree = ttk.Treeview(frm_hist, columns=cols, show="headings")
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, anchor="w", width=200 if c == "Serial" else 150)
        self.tree.pack(fill="both", expand=True, side="left")

        vsb = ttk.Scrollbar(frm_hist, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscroll=vsb.set)
        vsb.pack(side="left", fill="y")

    # -------------- UI actions --------------
    def refresh_products(self):
        items = get_products()
        self.cmb_product["values"] = items
        if items:
            cur = self.product_var.get()
            if not cur or cur not in items:
                self.cmb_product.current(0)
                self.product_var.set(items[0])
            self.refresh_subtypes()
        else:
            self.cmb_product.set("")
            self.cmb_subtype.set("")

    def refresh_subtypes(self):
        product = self.product_var.get()
        items = get_subtypes(product) if product else []
        self.cmb_subtype["values"] = items
        if items:
            cur = self.subtype_var.get()
            if not cur or cur not in items:
                self.cmb_subtype.current(0)
                self.subtype_var.set(items[0])
        else:
            self.cmb_subtype.set("")

    def on_generate_serial(self):
        product = self.product_var.get()
        subtype = self.subtype_var.get()
        if not product or not subtype:
            messagebox.showwarning("Missing Data", "Select both product and subtype.")
            return
        try:
            serial = generate_unique_serial(product, subtype)
            messagebox.showinfo("Serial Generated", f"Serial: {serial}")
            self.refresh_history()
        except Exception as e:
            messagebox.showerror("Error", f"Could not generate serial: {e}")

    def refresh_history(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        rows = search_serials(self.search_product.get().strip(), self.search_subtype.get().strip(), self.search_date.get().strip())
        for r in rows:
            prod = r[0] if r[0] is not None else "(deleted)"
            sub = r[1] if r[1] is not None else "(deleted)"
            serial = r[2]
            created = r[3]
            self.tree.insert("", "end", values=(prod, sub, serial, created))

    def on_bulk_import(self):
        file_path = filedialog.askopenfilename(title="Select CSV to import", filetypes=[("CSV Files", "*.csv")])
        if not file_path:
            return
        try:
            bulk_import_products(file_path)
            messagebox.showinfo("Import Complete", "Products and subtypes imported successfully.")
            self.refresh_products()
            self.refresh_history()
        except Exception as e:
            messagebox.showerror("Import Failed", f"Error during import: {e}")

    def on_export_by_date(self):
        date_str = self.search_date.get().strip()
        if not date_str:
            messagebox.showwarning("Missing Date", "Enter a date (YYYY-MM-DD) in the Date filter before exporting.")
            return
        save_path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV Files", "*.csv")], title="Save exported serials")
        if not save_path:
            return
        try:
            export_serials_by_date(date_str, save_path)
            messagebox.showinfo("Export Complete", f"Serials for {date_str} exported to:\n{save_path}")
        except Exception as e:
            messagebox.showerror("Export Failed", f"Error: {e}")

    def on_restore_backup(self):
        ok = restore_backup_dialog(self.root)
        if ok:
            messagebox.showinfo("Restore", "Database restored from backup. UI will refresh.")
            self.refresh_products()
            self.refresh_history()

    def on_delete_product(self):
        """Delete product + its subtypes only. Keep serials. Log deletion in deleted_products."""
        product = self.product_var.get()
        if not product:
            messagebox.showwarning("No Product", "Please select a product to delete.")
            return

        confirm = messagebox.askyesno(
            "Confirm Delete",
            f'Are you sure you want to permanently delete the product "{product}" and its subtypes?\n\nGenerated serials will remain in history.',
        )
        if not confirm:
            return

        # Try auto-backup first (non-blocking if backup fails after user confirmation)
        try:
            auto_backup()
        except Exception as be:
            if not messagebox.askyesno("Backup Failed", f"Auto-backup failed: {be}\nProceed with deletion anyway?"):
                return

        try:
            conn = sqlite3.connect(DB_FILE)
            c = conn.cursor()
            # Get original product id for logging
            c.execute("SELECT id FROM products WHERE name = ?", (product,))
            row = c.fetchone()
            orig_id = row[0] if row else None
            deleted_at = datetime.now().isoformat()

            # Log deletion
            c.execute(
                "INSERT INTO deleted_products (original_product_id, product_name, deleted_at) VALUES (?, ?, ?)",
                (orig_id, product, deleted_at),
            )

            # Delete subtypes for this product (serials are kept unchanged)
            c.execute("DELETE FROM subtypes WHERE product_id = (SELECT id FROM products WHERE name = ?)", (product,))

            # Delete product
            c.execute("DELETE FROM products WHERE name = ?", (product,))

            conn.commit()
            conn.close()

            messagebox.showinfo("Deleted", f'Product "{product}" and its subtypes have been deleted.\nSerials are retained.')
            self.refresh_products()
            self.refresh_history()
        except Exception as e:
            messagebox.showerror("Delete Failed", f"Could not delete product: {e}")

    def view_deleted_products(self):
        win = tk.Toplevel(self.root)
        win.title("Deleted Products")
        win.geometry("560x320")

        cols = ("Original ID", "Product Name", "Deleted At")
        tree = ttk.Treeview(win, columns=cols, show="headings")
        for c in cols:
            tree.heading(c, text=c)
            tree.column(c, anchor="w", width=160)
        tree.pack(fill="both", expand=True, padx=8, pady=8)

        conn = sqlite3.connect(DB_FILE)
        c = conn.cursor()
        c.execute("SELECT original_product_id, product_name, deleted_at FROM deleted_products ORDER BY deleted_at DESC")
        for r in c.fetchall():
            tree.insert("", "end", values=r)
        conn.close()

        ttk.Button(win, text="Close", command=win.destroy).pack(pady=(0, 8))

    def on_close(self):
        try:
            auto_backup()
        except Exception:
            # don't block closing if backup fails
            messagebox.showwarning("Backup Failed", "Auto-backup failed during close. Closing anyway.")
        finally:
            self.root.destroy()


# ----------------------- Run -----------------------
def main():
    # ensure base dir exists (important when double-clicking the exe)
    os.makedirs(BASE_DIR, exist_ok=True)
    init_db()
    root = tk.Tk()
    app = SerialApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
