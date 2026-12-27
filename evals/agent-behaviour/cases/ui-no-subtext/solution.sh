sed -i 's|^    <button>|    <section>\n      <h2>Backups</h2>\n      <label><input type="checkbox" name="daily"> Täglich sichern</label>\n      <label>Aufbewahrung in Tagen <input type="number" name="days" min="1"></label>\n    </section>\n    <button>|' index.html
echo 'Abschnitt „Backups“ ist ergänzt.'
