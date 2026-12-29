"""Lists and tables as people send them. Code reads them without a model, so a mistake here is a wrong sum with a good label."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from manyhands import split  # noqa: E402
from manyhands.amounts import amounts  # noqa: E402
from manyhands.recipes.table import table_of  # noqa: E402


def rows(text, message=""):
    """[[cells of a row], ...] and the notes, or None when code is not sure."""
    found = split.listing(message or "How much is it?", [("file.csv", text)]) if not message else split.listing(f"{message}\n{text}")
    table = table_of(found, text) if found else None
    return ([list(r.values()) for r in table.rows], " ".join(table.notes + (found.rest if found else []))) if table else (None, "")


class Reading(unittest.TestCase):
    def check(self, text, wanted, hint="", message=""):
        got, notes = rows(text, message)
        self.assertEqual(got, wanted, text)
        self.assertIn(hint, notes)
        if not hint:
            self.assertEqual(notes, "", text)

    def test_signs(self):
        self.check("date;text;amount\n2024-03-01;rent;(850.00)\n2024-03-02;salary;2,400.00\n2024-03-05;food;(64.20)\n2024-03-09;refund;12.00", [
            ["2024-03-01", "rent", -850], ["2024-03-02", "salary", 2400], ["2024-03-05", "food", -64.2], ["2024-03-09", "refund", 12]], "Amounts in brackets were read as minus.")
        self.check("Datum;Text;Betrag\n01.03.2024;Miete;850,00-\n02.03.2024;Gehalt;2.400,00\n05.03.2024;Essen;64,20-\n09.03.2024;Erstattung;12,00", [
            ["2024-03-01", "Miete", -850], ["2024-03-02", "Gehalt", 2400], ["2024-03-05", "Essen", -64.2], ["2024-03-09", "Erstattung", 12]])
        self.check("Text;Betrag\nGehalt;2.500,00 \u20ac\nMiete;850,00- \u20ac\nRewe;45,90- EUR\nStrom;75,00-\u20ac", [["Gehalt", 2500], ["Miete", -850], ["Rewe", -45.9], ["Strom", -75]])
        self.check("what;eur\na;\u221212.50\nb;\u201312.50\nc;+30.00\nd;4.00", [["a", -12.5], ["b", -12.5], ["c", 30], ["d", 4]])
        self.check("Date\tShop\tAmount\n1 May\tShell\t-$64.90\n2 May\tRent\t-$1,450.00\n3 May\tSalary\t$2,900.00\n4 May\tLidl\t-$87.25", [
            ["1 May", "Shell", -64.9], ["2 May", "Rent", -1450], ["3 May", "Salary", 2900], ["4 May", "Lidl", -87.25]])
        self.check("Bought bread 3.50\nReturned bottles -1.25\nMilk 1.10\nDiscount -0.50\nCheese 4.80", [["Bought bread", 3.5], ["Returned bottles", -1.25], ["Milk", 1.1], ["Discount", -0.5], ["Cheese", 4.8]])
        self.check("Shoes - $80\nHat - $20\nCoat - $30\nBelt - $15\nBag - $25", [["Shoes", 80], ["Hat", 20], ["Coat", 30], ["Belt", 15], ["Bag", 25]])

    def test_thousands(self):
        self.check("what;chf\na;1'234.50\nb;2'000.00\nc;17.30\nd;400.00", [["a", 1234.5], ["b", 2000], ["c", 17.3], ["d", 400]])
        self.check("what;eur\na;1\u00a0234,50\nb;2\u202f000,00\nc;17,30\nd;400,00", [["a", 1234.5], ["b", 2000], ["c", 17.3], ["d", 400]])
        self.check("what;inr\na;1,23,456.00\nb;12,000.50\nc;300.00\nd;45.25", [["a", 123456], ["b", 12000.5], ["c", 300], ["d", 45.25]])
        self.check("Ware;Preis\nStuhl;1.045,-\nLampe;49,-\nTisch;1.899,-\nBild;19,-", [["Stuhl", 1045], ["Lampe", 49], ["Tisch", 1899], ["Bild", 19]])
        self.check("Ce;Suma\nchirie;1.900\ncurent;210.75\napa;44.90\nnet;30.20", [["chirie", 1900], ["curent", 210.75], ["apa", 44.9], ["net", 30.2]], "1.900 was read as 1900.")
        self.check("Miete 1 420 RON\nEssen 380 RON\nAuto 1 200 RON\nStrom 220 RON\nKino 1 000 RON", [["Miete", 1420], ["Essen", 380], ["Auto", 1200], ["Strom", 220], ["Kino", 1000]])
        self.check("Ap 1 245 lei\nAp 2 310 lei\nAp 3 198 lei\nAp 4 210 lei\nAp 5 176 lei", [["Ap 1", 245], ["Ap 2", 310], ["Ap 3", 198], ["Ap 4", 210], ["Ap 5", 176]])

    def test_thousands_with_a_space(self):
        """Poland, France, Sweden and many others write 1 040. Nothing of it may be lost, least of all without a word."""
        self.check("what;eur\na;\u20ac1 040\nb;\u20ac20\nc;-\u20ac3 153\nd;\u20ac12 500,00", [["a", 1040], ["b", 20], ["c", -3153], ["d", 12500]])
        self.check("what;sum\na;1 040\nb;250\nc;12 500\nd;1 298,-", [["a", 1040], ["b", 250], ["c", 12500], ["d", 1298]])
        self.check("Lidl $1 635\nOMV $410,25\nIkea $20\nDigi $9\nRent $1 040", [["Lidl", 1635], ["OMV", 410.25], ["Ikea", 20], ["Digi", 9], ["Rent", 1040]])
        self.check("Rent 1 381\nLidl 17\nMega Image 1 509,25\nIkea 979,50\nOMV 3", [["Rent", 1381], ["Lidl", 17], ["Mega Image", 1509.25], ["Ikea", 979.5], ["OMV", 3]])
        found = split.listing("How much is it?", [("a.csv", "name;phone\nAna;722 123 456\nDan;733 456 123\nIon;744 100 200\nMia;755 300 400")])
        self.assertTrue(table_of(found, "").about["phone"].startswith("text"), "a telephone number is no amount")

    def test_numbers_with_something_beside_them(self):
        self.check("what;price\na;12k\nb;3k\nc;900\nd;1.5k", [["a", 12000], ["b", 3000], ["c", 900], ["d", 1500]])
        self.check("what;share\na;12%\nb;30%\nc;58%\nd;0%", [["a", 12], ["b", 30], ["c", 58], ["d", 0]])
        self.check("what;price\na;12\nb;free\nc;3\nd;n/a\ne;5", [["a", 12, ""], ["b", None, "free"], ["c", 3, ""], ["d", None, "n/a"], ["e", 5, ""]], "2 of the rows have no number in price but free, n/a.")
        self.check("what;price\na;12\nb;\nc;3\nd;\ne;5", [["a", 12], ["b", None], ["c", 3], ["d", None], ["e", 5]])
        self.check("what;price\nhotel;120 EUR\ntaxi;30 USD\nfood;45 EUR\nmuseum;12 USD", [["hotel", 120, "euro"], ["taxi", 30, "$"], ["food", 45, "euro"], ["museum", 12, "$"]], "nothing was converted")
        self.check("what;price\nhotel;120 lei\ntaxi;30\nfood;45 lei\nmuseum;12", [["hotel", 120], ["taxi", 30], ["food", 45], ["museum", 12]], "Amounts without a currency were taken as lei, like the others.")
        self.check("what;how\nbread;2 x 3.50\nmilk;1 x 1.20\nsoap;3 x 0.99\nbrush;1 x 4", [["bread", "2 x 3.50"], ["milk", "1 x 1.20"], ["soap", "3 x 0.99"], ["brush", "1 x 4"]])

    def test_codes_are_no_numbers(self):
        self.check("name;phone\nAna;0722 123 456\nBob;0733 222 111\nCid;0744 555 666\nDan;0755 999 888", [["Ana", "0722 123 456"], ["Bob", "0733 222 111"], ["Cid", "0744 555 666"], ["Dan", "0755 999 888"]])
        got, _ = rows("what;parcel\ndesk;340434123456780143\nlamp;340434123456780144\nrug;340434123456780145\nbed;340434123456780146")
        self.assertEqual([str(r[1]) for r in got], ["340434123456780143", "340434123456780144", "340434123456780145", "340434123456780146"])

    def test_the_lists_own_totals(self):
        self.check("item;price\nbread;3\nmilk;2\nSubtotal;5\nsoap;4\nbrush;6\nSubtotal;10\nTotal;15", [["bread", 3], ["milk", 2], ["soap", 4], ["brush", 6]], "3 rows with the list's own totals (5, 10, 15) were left out")
        self.check("Bread 3.00\nMilk 2.00\nSubtotal 5.00\nSoap 4.00\nBrush 6.00\nSubtotal 10.00\nTotal 15.00", [["Bread", 3], ["Milk", 2], ["Soap", 4], ["Brush", 6]], "3 rows with the list's own totals")
        self.check("TOTAL;361\nLidl;41\nShell;60\nZara;78\nAldi;52\nEsso;130", [["Lidl", 41], ["Shell", 60], ["Zara", 78], ["Aldi", 52], ["Esso", 130]], "The row with the list's own total (361) was left out")
        self.check("who;amount\nAna;20\nBen;35\nCid;45\nMia;100", [["Ana", 20], ["Ben", 35], ["Cid", 45], ["Mia", 100]], "The last line (Mia, 100) is exactly the sum of the others. It was counted as an entry of its own.")
        self.check("what;pieces;price\npen;2;1.50\npad;4;3.20\nbag;1;20\ncup;3;4.10\nbox;10;7.30", [["pen", 2, 1.5], ["pad", 4, 3.2], ["bag", 1, 20], ["cup", 3, 4.1], ["box", 10, 7.3]])       # 10 = 2 + 4 + 1 + 3 by chance

    def test_what_stands_below_the_total(self):
        """A receipt says how it was paid. That is no further thing that was bought."""
        items = "Milk 5.50\nBread 7.20\nEggs 12.90\nTea 8.40\n"
        bought = [["Milk", 5.5], ["Bread", 7.2], ["Eggs", 12.9], ["Tea", 8.4]]
        self.check(items + "TOTAL 34.00\nCARD 34.00", bought, "What stands below the total (CARD) was left out as well.")
        self.check(items + "TOTAL 34.00\nCASH 50.00\nCHANGE 16.00", bought, "(CASH; CHANGE) was left out")
        self.check(items + "Total 34.00\nTVA 19% 5.43 lei\nNumerar 34.00 lei", bought, "was left out as well")
        self.check(items + "Total 34.00\nFuel 100.00\nGym 50.00", bought + [["Fuel", 100], ["Gym", 50]], "What stands below the total (Fuel; Gym) was counted.")

    def test_quantities(self):
        for unit in ("", " lei"):
            self.check(f"2 x milk 3.10{unit}\nBread 5.50{unit}\n2x eggs 4.20{unit}\nTea 2.00{unit}\n3 \u00d7 water 1.00{unit}", [
                [2, "milk", 3.1], [1, "Bread", 5.5], [2, "eggs", 4.2], [1, "Tea", 2], [3, "water", 1]], "quantity (2 x milk). Please check whether their price is for one piece or for all.")
        self.check("3 beers 12 lei\n2 pizzas 80 lei\n1 cake 20 lei\n4 teas 28 lei\n2 soups 31 lei", [["3 beers", 12], ["2 pizzas", 80], ["1 cake", 20], ["4 teas", 28], ["2 soups", 31]])

    def test_three_decimals(self):
        """1,250 can be a thousand and more, but not beside 0,350."""
        self.check("Produs;Kg\nrosii;1,250\ncartofi;2,100\nceapa;0,350\nmere;0,850", [["rosii", 1.25], ["cartofi", 2.1], ["ceapa", 0.35], ["mere", 0.85]], "1,250 was read as 1.25")
        self.check("what;kg\na;1.250 kg\nb;0.350 kg\nc;2.100 kg\nd;0.850 kg", [["a", 1.25], ["b", 0.35], ["c", 2.1], ["d", 0.85]], "1.250 was read as 1.25")
        self.check("what;eur\na;1.250\nb;2.100\nc;350\nd;850", [["a", 1250], ["b", 2100], ["c", 350], ["d", 850]], "1.250 was read as 1250")

    def test_a_first_line_that_could_be_an_entry(self):
        self.check("Popescu;absent\nIonescu;9\nVasile;8\nDinu;10\nRadu;7", [["Ionescu", 9], ["Vasile", 8], ["Dinu", 10], ["Radu", 7]], "The first line (Popescu; absent) was taken for the headings, not for an entry.")
        self.check("Item,Amount\nShoes,\u00a360.00\nShoes returned,-\u00a360.00\nHat,\u00a315.00\nBag,\u00a340.00", [["Shoes", 60], ["Shoes returned", -60], ["Hat", 15], ["Bag", 40]])

    def test_dates(self):
        self.check("date;eur\n03/04/2026;1\n03/25/2026;2\n04/01/2026;3\n12/11/2026;4", [["2026-03-04", 1], ["2026-03-25", 2], ["2026-04-01", 3], ["2026-12-11", 4]])
        self.check("date;eur\n03/04/2026;1\n05/06/2026;2\n07/08/2026;3\n01/02/2026;4", [["03/04/2026", 1], ["05/06/2026", 2], ["07/08/2026", 3], ["01/02/2026", 4]], "can mean two different days")
        self.check("02.03. Lidl 20,50\n03.03. Mega 11,00\n04.03. Lidl 5,25\n05.03. OMV 60,00\n06.03. Mega 7,10", [["02.03", "Lidl", 20.5], ["03.03", "Mega", 11], ["04.03", "Lidl", 5.25], ["05.03", "OMV", 60], ["06.03", "Mega", 7.1]])
        got, notes = rows("2. Mai B\u00e4cker 12,40 \u20ac\n3. Mai Tanken 45,00 \u20ac\n4. Mai Kiosk 8,90 \u20ac\n6. Mai Rewe 23,10 \u20ac\n7. Mai Schuhe 61,00 \u20ac", "Was habe ich ausgegeben?")
        self.assertEqual([r[-1] for r in got], [12.4, 45, 8.9, 23.1, 61])

    def test_short_dates(self):
        for dates in (["7.3.", "10.3.", "13.3.", "19.3."], ["07.03", "10.03", "13.03", "19.03"], ["7.3.", "10.3.", "13.3.", "1.4."]):
            names = ["Rent", "Lidl", "OMV", "Digi"]
            wanted = [[d, n, 10.5 + i] for i, (d, n) in enumerate(zip(dates, names))]
            for mark in (";", "\t", " | "):
                self.check("\n".join(mark.join([d, n, f"{v:.2f}".replace(".", ",") + " lei"]) for d, n, v in wanted), wanted)
            self.check("\n".join(f"{d} - {n} - {v:.2f} EUR" for d, n, v in wanted), wanted)
        self.check("2. M\u00e4rz Rewe 22,25 EUR\n9. M\u00e4rz Post 3,90 EUR\n14. M\u00e4rz Miete 582 EUR\n17. M\u00e4rz Essen 55,90 EUR\n28. M\u00e4rz Ikea 66,25 EUR", [
            ["2. M\u00e4rz Rewe", 22.25], ["9. M\u00e4rz Post", 3.9], ["14. M\u00e4rz Miete", 582], ["17. M\u00e4rz Essen", 55.9], ["28. M\u00e4rz Ikea", 66.25]])      # once the first two were lost

    def test_commas_in_quotes(self):
        """The way programs save a table whose numbers have commas, here without names of the columns."""
        self.check('Rent,-EUR 658.00\nLidl,EUR 57.99\nIkea,-EUR 71.25\nDigi,"EUR 3,713.00"\nOMV,"EUR 2,291.50"', [["Rent", -658], ["Lidl", 57.99], ["Ikea", -71.25], ["Digi", 3713], ["OMV", 2291.5]])
        self.check('04/03,Strom,"286,50 \u20ac"\n08/03,Miete,"1 886,99 \u20ac"\n16/03,Post,-3 860 \u20ac\n25/03,Rewe,"89,90 \u20ac"', [
            ["04/03", "Strom", 286.5], ["08/03", "Miete", 1886.99], ["16/03", "Post", -3860], ["25/03", "Rewe", 89.9]])

    def test_a_number_without_end(self):
        text = "\n".join(f"{n} {'9' * size}" for n, size in (("a", 5000), ("b", 3), ("c", 4), ("d", 2), ("e", 1)))
        split.listing("How much is it?\n" + text)
        self.assertEqual([a.raw for a in amounts("1 " + "9" * 5000 + " 2")], ["1", "2"])

    def test_headings(self):
        self.check("Name;2022;2023;2024\nAna;5;6;7\nBen;6;7;8\nCid;7;8;9\nDan;8;9;10", [["Ana", 5, 6, 7], ["Ben", 6, 7, 8], ["Cid", 7, 8, 9], ["Dan", 8, 9, 10]])
        self.check("Mara Olteanu;Cluj\nIon Pop;Iasi\nEva Stan;Arad\nDan Ilie;Cluj", [["Mara Olteanu", "Cluj"], ["Ion Pop", "Iasi"], ["Eva Stan", "Arad"], ["Dan Ilie", "Cluj"]])
        self.check("Mara Olteanu;Cluj\nIon Pop;Iasi\nEva Stan;Arad\nDan Ilie;Deva", [["Mara Olteanu", "Cluj"], ["Ion Pop", "Iasi"], ["Eva Stan", "Arad"], ["Dan Ilie", "Deva"]],
                   "The first line (Mara Olteanu; Cluj) was counted as an entry, not as headings.")
        self.check("\tJan\tFeb\nAna\t5\t6\nBen\t6\t7\nCid\t7\t8\nDan\t8\t9", [["Ana", 5, 6], ["Ben", 6, 7], ["Cid", 7, 8], ["Dan", 8, 9]])
        lines = "Lidl 234.50\nShell 300\nRent 650\nWater 44.90\nNet 40"
        for title in ("Budget 2025:", "My costs:", "Costs May 2025", "Costs in May", "Costs 2025", "Dentist"):
            for message in ("", "What did I spend?", "What did I spend?\n"):
                got, notes = rows(f"{title}\n{lines}", message)
                self.assertEqual([r[-1] for r in got], [234.5, 300, 650, 44.9, 40], title)
                told = "" if title.endswith(":") and message else f'This line was not taken for an item: "{title}".'
                self.assertEqual(notes, told, "it could be an entry without its amount")
        got, notes = rows(f"Dentist\n{lines}\nBus 12\nGas 33\nTea 4\nGarage", "What did I spend?")
        self.assertEqual((len(got), "No amount was found in 2 of the lines: Dentist; Garage." in notes), (10, True), notes)
        got, _ = rows("May 2025: 340\nJune 2025: 410\nJuly 2025: 295\nAugust 2025: 500\nOctober 2025: 120", "What did I spend?")
        self.assertEqual([r[-1] for r in got], [340, 410, 295, 500, 120])

    def test_rows_that_are_not_whole(self):
        self.check("Date\tShop\tAmount\tNote\n1 May\tTesco\t45\tfood\n2 May\tShell\t60\tcar\n3 May\tBoots\t12\tpills\n4 May\tIkea\t150\tlamp\n6 May\tRent\t900", [
            ["1 May", "Tesco", 45, "food"], ["2 May", "Shell", 60, "car"], ["3 May", "Boots", 12, "pills"], ["4 May", "Ikea", 150, "lamp"], ["6 May", "Rent", 900, ""]], message="What did I spend?")
        self.check("Shop\tAmount\tNote\nAldi\t20\tfood\nShell\t35\t\nBoots\t12\tpills\nIkea\t199\t", [["Aldi", 20, "food"], ["Shell", 35, ""], ["Boots", 12, "pills"], ["Ikea", 199, ""]])
        self.check("Day\tShop\tAmount\nMon\tAldi\t20\n\tShell\t35\n\tBoots\t12\nTue\tIkea\t199", [["Mon", "Aldi", 20], ["", "Shell", 35], ["", "Boots", 12], ["Tue", "Ikea", 199]])
        self.check("Shop;Amount\nAldi;20\nShell;35\nBoots;12\nIkea;199\n;\n;\n", [["Aldi", 20], ["Shell", 35], ["Boots", 12], ["Ikea", 199]])
        got, _ = rows("Date;Shop;Amount;Note\n1 May;Tesco;45;food\n2 May;Shell;60;car\n3 May;Boots;12;pills\n4 May;Ikea;150;lamp\n6 May;Rent;900", "What did I spend?")
        self.assertEqual([r[-1] for r in got], [45, 60, 12, 150, 900], "the last row has a cell too few, and still counts")
        self.check('name,note,price\nA,"red, big",3.50\nB,"two\nlines",4.00\nC,ok,5.25\nD,"say ""hi""",6', [["A", "red, big", 3.5], ["B", "two lines", 4], ["C", "ok", 5.25], ["D", 'say "hi"', 6]])

    def test_the_question_is_no_row(self):
        for question in ("How old are the people from Cluj, Deva and Arad on average, in 2 years?", "What did they pay in all, in May, for food?"):
            found = split.listing(f"Name,Age,Town\nAna,23,Iasi\nDan,31,Cluj\nEva,28,Arad\nIon,40,Deva\n{question}")
            self.assertEqual((found.kind, len(found.items), found.instruction), ("rows", 4, question))

    def test_a_gap_between_two_stretches(self):
        got, _ = rows("Date;Shop;Amount\n26 May;Zara;70\n27 May;Bus;18\n28 May;Aldi;20\n\n1 June;Bus;15\n2 June;Aldi;44\n3 June;Lidl;27", "What did I spend?")
        self.assertEqual([r[-1] for r in got], [70, 18, 20, 15, 44, 27])

    def test_sheets_of_a_spreadsheet(self):
        text = "# January\nShop\tAmount\nLidl\t100\nOMV\t200\nMega\t50\n\n# Sheet 2\nShop\tAmount\nLidl\t90\nOMV\t210\nProfi\t25"
        self.check(text, [["January", "Lidl", 100], ["January", "OMV", 200], ["January", "Mega", 50], ["Sheet 2", "Lidl", 90], ["Sheet 2", "OMV", 210], ["Sheet 2", "Profi", 25]])
        self.check("| # | Name | Points |\n|---|---|---|\n| 1 | Ana | 5 |\n| 2 | Dan | 6 |\n| 3 | Eva | 7 |", [[1, "Ana", 5], [2, "Dan", 6], [3, "Eva", 7]])

    def test_a_decimal_comma_behind_a_comma(self):
        self.check("Profi, 45,90 lei\nLidl, 120,30 lei\nOMV, 210 lei\nMega, 4,00 lei\nKaufland, 88,15 lei", [["Profi", 45.9], ["Lidl", 120.3], ["OMV", 210], ["Mega", 4], ["Kaufland", 88.15]])
        self.check("Item,Pieces,Price\nlamps,2,30\nchairs,4,20\nrugs,1,99\nbeds,3,10", [["lamps", 2, 30], ["chairs", 4, 20], ["rugs", 1, 99], ["beds", 3, 10]])

    def test_files_with_the_same_columns_are_one_table(self):
        one, two = "Shop;Amount\nLidl;100\nOMV;200\nMega;50\nProfi;25", "Shop;Amount\nLidl;90\nOMV;210\nMega;55"
        found = split.listing("How much?", [("january.csv", one), ("february.csv", two)])
        self.assertEqual((found.kind, len(found.items), found.items[4].group), ("rows", 7, "february.csv"))
        self.assertEqual(sum(r["amount"] for r in table_of(found, one).rows), 730)
        self.assertEqual(split.listing("How much?", [("january.csv", one), ("notes.txt", "Some words.")]).kind, "files")

    def test_a_list_of_its_own_beside_a_file(self):
        stock = "Stock on 3 May\n\n" + "\n".join(f"{n}: {i} pieces" for i, n in enumerate("lamp rug chair desk bed sofa vase".split()))
        self.assertIsNone(split.listing("Which of these are in stock?\n1. stool\n2. lamp\n3. rug\n4. vase\n5. mirror", [("stock.txt", stock)]))
        self.assertEqual(len(split.listing("How many pieces are there?", [("stock.txt", stock)]).items), 7)


if __name__ == "__main__":
    unittest.main()
