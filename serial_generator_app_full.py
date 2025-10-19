# ---------------------- Methods continued ----------------------
    def refresh_subtypes(self):
        items = get_subtypes(self.product_var.get())
        self.cmb_subtype['values'] = items
        if items:
            self.cmb_subtype.current(0)

    def generate_serial_ui(self):
        product = self.product_var.get()
        subtype = self.subtype_var.get()
        if not product or not subtype:
            messagebox.showwarning('Missing Data', 'Select both product and subtype.')
            return
        serial = generate_serial(product, subtype)
        messagebox.showinfo('Serial Generated', f'Serial: {serial}')
        self.refresh_history()

    def refresh_history(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        rows = search_serials(self.search_product.get(), self.search_subtype.get(), self.search_date.get())
        for r in rows:
            self.tree.insert('', 'end', values=r)

    def bulk_import_ui(self):
        file_path = filedialog.askopenfilename(filetypes=[('CSV Files', '*.csv')])
        if not file_path:
            return
        bulk_import_products(file_path)
        self.refresh_products()
        messagebox.showinfo('Import Complete', 'Products and subtypes imported successfully.')

    def export_by_date_ui(self):
        date_str = self.search_date.get()
        if not date_str:
            messagebox.showwarning('Missing Date', 'Please enter a date (YYYY-MM-DD) to export.')
            return
        save_path = filedialog.asksaveasfilename(defaultextension='.csv',
                                                 filetypes=[('CSV Files', '*.csv')],
                                                 title='Save Exported Serials')
        if not save_path:
            return
        export_serials_by_date(date_str, save_path)
        messagebox.showinfo('Export Complete', f'Serials for {date_str} exported successfully.')

    def on_close(self):
        auto_backup()
        messagebox.showinfo('Backup Created', 'Auto-backup created successfully before closing.')
        self.root.destroy()

# ---------------------- Main ----------------------
if __name__ == '__main__':
    init_db()
    root = tk.Tk()
    app = SerialApp(root)
    root.mainloop()