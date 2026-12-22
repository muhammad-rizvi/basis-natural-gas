"""Build storage_valuation.xlsx: what is one year of seasonal gas storage worth?

The workbook does all the math with live formulas. This script only lays out the
cells and fills in the Henry Hub price history. It needs data/silver/ from
python -m basis.transforms.
"""

import argparse
import re
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.formatting.rule import CellIsRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from basis import config, transforms

OUTPUT = Path(__file__).with_name("storage_valuation.xlsx")

MONTHS = ["Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar"]
FIRST_MONTH = 4  # a storage year runs from April to March
SUMMER_MONTHS = 7  # April to October

FERC = "https://www.ferc.gov/sites/default/files/2020-05/20041020081349-final-gs-report.pdf"
HEAT = "https://www.eia.gov/dnav/ng/hist/nga_epg0_vgth_nus_btucfa.htm"
CIG_TARIFF = (
    "https://pscdocs.utah.gov/misc/26docs/2699902/"
    "344277CIGTrfImplmntNwRtSchdlESDTFERCRP263333-11-2026.pdf"
)
CIG_FUEL = (
    "https://pipeline2.kindermorgan.com/Documents/CIG/"
    "RP26-1190-000_-_Annual_Fuel_and_LUF_True-up_Filing_Aug_2026-20260831155005.pdf"
)

# Styles

INK, BLUE, ORANGE, GRAY = "1F2933", "257DE0", "F47230", "6B7280"
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")
HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
SECTION_FILL = PatternFill("solid", fgColor="E8EEF6")
BOX_FILL = PatternFill("solid", fgColor="F5F7FA")
THIN = Side(style="thin", color="C9D1DB")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
TOTAL = Border(top=Side(style="thin", color=INK))

VOLUME = '#,##0.00;(#,##0.00);"-"'
MONEY = '$#,##0.00;[Red]($#,##0.00);"-"'  # millions of dollars
PRICE = "$#,##0.00;[Red]($#,##0.00);$0.00"  # dollars per MMBtu
SMALL_PRICE = "$0.0000"
PERCENT = "0.0%"


def font(**options):
    return Font(name="Arial", **{"size": 10, "color": INK, **options})


# Price history


def storage_years(henry_hub):
    """Return monthly average prices, one row per complete April to March year.

    Copies on market holidays and blank prices are left out, as in the gold table.
    """
    trades = henry_hub[~henry_hub["market_closed"]].dropna(subset=["price_usd_mmbtu"])
    last_day = henry_hub["period_end"].max()
    monthly = trades.groupby(trades["period_end"].dt.to_period("M"))["price_usd_mmbtu"].mean()
    # A month counts once a later month has prices, so none is averaged half-way.
    monthly = monthly[monthly.index < last_day.to_period("M")]
    start_year = monthly.index.year - (monthly.index.month < FIRST_MONTH)
    column = (monthly.index.month - FIRST_MONTH) % len(MONTHS)
    years = pd.DataFrame({"year": start_year, "column": column, "price": monthly.to_numpy()})
    table = years.pivot(index="year", columns="column", values="price")
    table = table.reindex(columns=range(len(MONTHS))).dropna()
    table.columns = MONTHS
    table.index = [f"{year}-{(year + 1) % 100:02}" for year in table.index]
    return table


def price_dates(henry_hub, years):
    """Return the last price day that the history uses, and when it was public."""
    end = pd.Timestamp(year=int(years.index[-1][:4]) + 1, month=3, day=31)
    used = henry_hub[henry_hub["period_end"] <= end]
    return used["period_end"].max(), used["release_date"].max()


# Workbook


def inputs(summer_price, winter_price, year_count):
    """Every number the model uses: name, label, value, unit, format, kind, source, limits."""
    history = f"Average of {year_count} storage years on the History sheet, rounded to a cent"
    return {
        "Prices": [
            ("Summer_Price", "Summer price (you buy)", summer_price, "$/MMBtu", PRICE,
             "From data", f"EIA Henry Hub spot, April to October. {history}.", None, (0, 1000)),
            ("Winter_Price", "Winter price (you sell)", winter_price, "$/MMBtu", PRICE,
             "From data", f"EIA Henry Hub spot, November to March. {history}.", None, (0, 1000)),
        ],
        "Storage site": [
            ("Working_Capacity", "Working capacity", 10, "Bcf", "#,##0.0",
             "Assumption", "Made-up site. Working gas is the part you can take out again.",
             None, (0, 100000)),
            ("Max_Injection", "Maximum injection rate", 0.05, "Bcf per day", "0.000",
             "Assumption", "Fills 10 Bcf in 200 days. FERC (2004) gives 200 to 250 days for a "
             "depleted gas field.", FERC, (0, 1000)),
            ("Max_Withdrawal", "Maximum withdrawal rate", 0.07, "Bcf per day", "0.000",
             "Assumption", "Empties 10 Bcf in 143 days. FERC (2004) gives 100 to 150 days for a "
             "depleted gas field.", FERC, (0, 1000)),
            ("Start_Date", "First day of the storage year", pd.Timestamp("2027-04-01"), "date",
             "mmm d, yyyy", "Assumption", "The next April. NPV is the value on this day. "
             "Change the year only: History runs from April to March.",
             None, None),
            ("Injection_Months", "Injection months", SUMMER_MONTHS, "months", "0",
             "Assumption", "April to October, the usual season. The remaining months withdraw.",
             None, (1, 11)),
        ],
        "Costs": [
            ("Storage_Fee", "Storage fee (rent)", 0.64, "$/MMBtu of capacity per year", PRICE,
             "Assumption", "Median of 20 storage tariffs in a FERC report from 2004. Old: replace "
             "it with a current quote.", FERC, (0, 1000)),
            ("Fuel_Loss", "Fuel used, share of gas bought", 0.0063, "%", "0.00%",
             "Assumption", "Gas burned to run the site. Colorado Interstate Gas, from October 2026.",
             CIG_FUEL, (0, 0.99)),
            ("Injection_Cost", "Cost to inject", 0.0082, "$/MMBtu", SMALL_PRICE,
             "Assumption", "Colorado Interstate Gas, 2026 tariff for firm storage.",
             CIG_TARIFF, (0, 1000)),
            ("Withdrawal_Cost", "Cost to withdraw", 0.0082, "$/MMBtu", SMALL_PRICE,
             "Assumption", "Colorado Interstate Gas, 2026 tariff for firm storage.",
             CIG_TARIFF, (0, 1000)),
            ("Discount_Rate", "Discount rate", 0.08, "% per year", PERCENT,
             "Assumption", "Chosen, not sourced. It covers the cost of having money tied up in "
             "stored gas, so no separate interest cost is charged.", None, (0, 10)),
        ],
        "Fixed numbers": [
            ("MMBtu_per_Bcf", "Heat in one Bcf", 1.037, "million MMBtu per Bcf", "0.000",
             "From data", "EIA, U.S. average for 2025: 1,037 Btu per cubic foot.", HEAT,
             (0.001, 10)),
            ("Months_per_Year", "Months in a year", 12, "months", "0", "Fixed",
             "Splits the yearly fee and discount rate into months.", None, (12, 12)),
            ("Tolerance", "Rounding tolerance for checks", 0.000001, "Bcf", "0.000000", "Fixed",
             "Checks ignore differences smaller than this.", None, (0, 1)),
        ],
    }  # fmt: skip


def new_sheet(book, title, heading, subtitle, widths):
    sheet = book.create_sheet(title)
    sheet.sheet_view.showGridLines = False
    for column, width in widths.items():
        sheet.column_dimensions[column].width = width
    sheet["B1"] = heading
    sheet["B1"].font = font(size=16, bold=True)
    sheet["B2"] = subtitle
    sheet["B2"].font = font(color=GRAY)
    sheet.row_dimensions[1].height = 26
    return sheet


def put(sheet, cell, value, number_format=None, **font_options):
    target = sheet[cell]
    target.value = value
    target.font = font(**font_options)
    if number_format:
        target.number_format = number_format
    return target


def header(sheet, row, first, last, values, wrap=False):
    for column in range(first, last + 1):
        cell = sheet.cell(row, column)
        cell.fill = HEADER_FILL
        cell.font = font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(
            horizontal="left" if column == first else "center", vertical="center", wrap_text=wrap
        )
    for offset, value in enumerate(values):
        sheet.cell(row, first + offset).value = value


def section(sheet, row, first, last, title):
    for column in range(first, last + 1):
        sheet.cell(row, column).fill = SECTION_FILL
    sheet.cell(row, first).value = title
    sheet.cell(row, first).font = font(bold=True)


def text_box(sheet, cells, text, height):
    sheet.merge_cells(cells)
    first = cells.split(":")[0]
    put(sheet, first, text)
    sheet[first].alignment = Alignment(wrap_text=True, vertical="top")
    for row in sheet[cells]:
        for cell in row:
            cell.fill = BOX_FILL
            cell.border = BOX
    sheet.row_dimensions[sheet[first].row].height = height


def mark_input(cell):
    cell.fill = INPUT_FILL
    cell.border = BOX
    cell.font = font(color="0000FF")


def print_setup(sheet, area, orientation="landscape"):
    sheet.print_area = area
    sheet.page_setup.orientation = orientation
    sheet.page_setup.paperSize = sheet.PAPERSIZE_LETTER
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = sheet.page_margins.right = 0.4
    sheet.oddFooter.left.text = "Basis: seasonal storage valuation"
    sheet.oddFooter.center.text = "&A"
    sheet.oddFooter.right.text = "Page &P of &N"


READ_ME = (
    "How to read this model: you rent a storage site for one year, buy gas in summer, store it, "
    "and sell it in winter. Change any shaded cell below and every sheet updates. Schedule shows "
    "how much gas moves each month within the site's limits, and the cash that follows. Results "
    "shows the net present value (NPV): all the cash, valued on the first day of the storage year. "
    "It also shows how NPV changes with the price gap and the site's size. History applies the "
    "same site and costs to the real prices of each past year. The prices are averages of past "
    "spot prices, not futures prices you could lock in today, and most of the site's numbers are "
    "assumptions. The model values only the summer to winter price gap. It leaves out what a "
    "trader can earn by reacting to price moves during the year."
)


def build_inputs(book, summer_price, winter_price, year_count):
    """Fill the Inputs sheet and return each input's address, for use in formulas."""
    sheet = new_sheet(
        book, "Inputs", "Seasonal gas storage: what is one year worth?",
        "All money on the other sheets is in millions of U.S. dollars.",
        {"A": 2, "B": 34, "C": 14, "D": 29, "E": 13, "F": 78},
    )  # fmt: skip
    text_box(sheet, "B4:F4", READ_ME, 72)

    header(sheet, 6, 2, 6, ["Result with these inputs"])
    put(sheet, "B7", "Net present value (NPV)", bold=True, size=12)
    put(sheet, "C7", "=Results!C5", MONEY, bold=True, size=12)
    put(sheet, "D7", "$ million").alignment = Alignment(horizontal="left", indent=1)
    put(sheet, "E7", "=Results!C18", bold=True)
    put(sheet, "B8", "All schedule checks")
    put(sheet, "C8", "=Schedule!D42", bold=True)
    sheet["C8"].alignment = Alignment(horizontal="right")

    header(sheet, 10, 2, 6, ["Input", "Value", "Unit", "Kind", "Where it comes from"])
    address, row = {}, 11
    for title, items in inputs(summer_price, winter_price, year_count).items():
        section(sheet, row, 2, 6, title)
        row += 1
        for name, label, value, unit, number_format, kind, source, link, limits in items:
            put(sheet, f"B{row}", label)
            cell = put(sheet, f"C{row}", value, number_format)
            if kind != "Fixed":
                mark_input(cell)
            put(sheet, f"D{row}", unit)
            put(sheet, f"E{row}", kind, bold=kind == "Assumption",
                color="B45309" if kind == "Assumption" else INK)  # fmt: skip
            source_cell = put(sheet, f"F{row}", source)
            source_cell.alignment = Alignment(wrap_text=True, vertical="center")
            if link:
                source_cell.hyperlink = link
                source_cell.font = font(color="0563C1", underline="single")
            if len(source) > 85:
                sheet.row_dimensions[row].height = 27
            for column in "BCDE":
                indent = 1 if column == "D" else 0
                sheet[f"{column}{row}"].alignment = Alignment(
                    horizontal="left" if column == "D" else None, vertical="center", indent=indent
                )
            if limits:
                whole = name in ("Injection_Months", "Months_per_Year")
                rule = DataValidation(
                    type="whole" if whole else "decimal", operator="between",
                    formula1=str(limits[0]), formula2=str(limits[1]), showErrorMessage=True,
                    errorTitle=label, error=f"Enter a number from {limits[0]} to {limits[1]}.",
                )  # fmt: skip
                sheet.add_data_validation(rule)
                rule.add(cell)
            address[name] = f"Inputs!$C${row}"
            book.defined_names[name] = DefinedName(name, attr_text=address[name])
            row += 1
    put(sheet, f"B{row + 1}", "Shaded cells with blue text are the ones to change. "
        "The other sheets are formulas, apart from the past prices on History.",
        italic=True, color=GRAY)  # fmt: skip
    sheet.freeze_panes = "A3"
    print_setup(sheet, f"A1:F{row + 1}")
    return address


FIRST, LAST = 4, 15  # month columns D to O on Schedule and Workings
MONTH_COLUMNS = [get_column_letter(c) for c in range(FIRST, LAST + 1)]


def month_header(sheet, row, extra):
    header(sheet, row, 2, LAST + len(extra), [None, "Unit"])
    for column in MONTH_COLUMNS:
        cell = sheet[f"{column}{row}"]
        cell.value = "=Schedule!" + f"{column}$6" if sheet.title != "Schedule" else None
        cell.number_format = "mmm yy"
    for offset, title in enumerate(extra, start=1):
        sheet.cell(row, LAST + offset).value = title


def build_schedule(book, at):
    sheet = new_sheet(
        book, "Schedule", "Monthly schedule and cash flow",
        "Fill as fast as the site allows from the first month, then empty as fast as it allows.",
        {"A": 2, "B": 34, "C": 12, **{c: 9.5 for c in MONTH_COLUMNS}, "P": 11, "Q": 70},
    )  # fmt: skip
    put(sheet, "B4", "Gas to fill and empty this year", bold=True)
    put(sheet, "C4", "Bcf", color=GRAY)
    put(sheet, "D4", f"=MIN({at['Working_Capacity']},P12,P15)", VOLUME, bold=True)
    put(sheet, "E4", "The smallest of capacity, total injection limit and total withdrawal limit.",
        color=GRAY)  # fmt: skip

    month_header(sheet, 6, ["Total", "How each row works"])
    capacity, conversion = at["Working_Capacity"], at["MMBtu_per_Bcf"]
    # row: label, unit, formula ({c} this column, {p} the one before), format, total?, note
    rows = {
        7: ("Month number", None, None, "0", False, "Counts from the first month."),
        8: ("Days in the month", "days",
            f"=EDATE({at['Start_Date']},{{c}}7)-{{c}}6", "0", True, "Leap years included."),
        9: ("Season", None, f'=IF({{c}}7<={at["Injection_Months"]},"Inject","Withdraw")',
            None, False, "The first months inject, the rest withdraw."),
        11: ("Gas in storage at the start", "Bcf", "={p}17", VOLUME, False,
             "Last month's closing gas. The site starts empty."),
        12: ("Most you could inject", "Bcf",
             f'=IF({{c}}9="Inject",{at["Max_Injection"]}*{{c}}8,0)', VOLUME, True,
             "Injection rate times days, in injection months only."),
        13: ("Injected", "Bcf", "=MIN({c}12,$D$4-{c}11)*({c}9=\"Inject\")", VOLUME, True,
             "The smaller of the speed limit and the room left."),
        15: ("Most you could withdraw", "Bcf",
             f'=IF({{c}}9="Withdraw",{at["Max_Withdrawal"]}*{{c}}8,0)', VOLUME, True,
             "Withdrawal rate times days, in withdrawal months only."),
        16: ("Withdrawn", "Bcf", "=MIN({c}15,{c}11)", VOLUME, True,
             "The smaller of the speed limit and the gas left."),
        17: ("Gas in storage at the end", "Bcf", "={c}11+{c}13-{c}16", VOLUME, False,
             "Start plus injected minus withdrawn."),
        18: ("Share of capacity used", "%", f"=IF({capacity}>0,{{c}}17/{capacity},0)", "0%",
             False, "Closing gas divided by working capacity."),
        20: ("Fuel gas bought on top", "Bcf",
             f"={{c}}13/(1-{at['Fuel_Loss']})-{{c}}13", '0.000;(0.000);"-"', True,
             "Buy a little extra, because some is burned as fuel."),
        22: ("Buy gas to store", "$ million",
             f"=-{{c}}13*{conversion}*{at['Summer_Price']}", MONEY, True,
             "Bcf times heat content gives million MMBtu, times the summer price."),
        23: ("Buy fuel gas", "$ million",
             f"=-{{c}}20*{conversion}*{at['Summer_Price']}", MONEY, True,
             "Fuel gas at the summer price."),
        24: ("Injection and withdrawal costs", "$ million",
             f"=-({{c}}13*{at['Injection_Cost']}+{{c}}16*{at['Withdrawal_Cost']})*{conversion}",
             MONEY, True, "Paid on every unit moved."),
        25: ("Storage fee", "$ million",
             f"=-{capacity}*{conversion}*{at['Storage_Fee']}/{at['Months_per_Year']}",
             MONEY, True, "Paid on the full capacity, even when it is empty."),
        26: ("Sell gas", "$ million",
             f"={{c}}16*{conversion}*{at['Winter_Price']}", MONEY, True,
             "Gas withdrawn, at the winter price."),
        27: ("Net cash flow", "$ million", "=SUM({c}22:{c}26)", MONEY, True,
             "Adds the five rows above."),
        29: ("Discount factor", None,
             f"=1/(1+{at['Discount_Rate']})^({{c}}7/{at['Months_per_Year']})", "0.0000", False,
             "What $1 at the end of this month is worth on day one."),
        30: ("Present value", "$ million", "={c}27*{c}29", MONEY, True,
             "Net cash flow times the discount factor. The total is the NPV."),
        31: ("Running total of cash", "$ million", "={p}31+{c}27", MONEY, False,
             "How much money is tied up at each point."),
        35: ("Within capacity", None, f"={{c}}17<={capacity}+{at['Tolerance']}", None, False,
             "Closing gas is never above working capacity."),
        36: ("Within injection limit", None, f"={{c}}13<={{c}}12+{at['Tolerance']}", None, False,
             "Never faster than the injection rate."),
        37: ("Within withdrawal limit", None, f"={{c}}16<={{c}}15+{at['Tolerance']}", None, False,
             "Never faster than the withdrawal rate."),
        38: ("Never below empty", None, f"={{c}}17>=-{at['Tolerance']}", None, False,
             "You cannot withdraw gas you do not have."),
    }  # fmt: skip
    for row, title in {10: "Gas in", 14: "Gas out", 19: "Fuel", 21: "Cash flow",
                       28: "Value today", 34: "Checks"}.items():  # fmt: skip
        section(sheet, row, 2, LAST + 1, title)

    for index, column in enumerate(MONTH_COLUMNS):
        before = MONTH_COLUMNS[index - 1] if index else None
        put(sheet, f"{column}6", f"=EDATE({at['Start_Date']},{column}7-1)", "mmm yy",
            bold=True, color="FFFFFF")  # fmt: skip
        put(sheet, f"{column}7", f"={before}7+1" if before else 1, "0")
        for row, (_, _, formula, number_format, *_) in rows.items():
            if formula is None:
                continue
            if before is None:
                formula = {11: "=0", 31: "={c}27"}.get(row, formula)
            cell = put(sheet, f"{column}{row}", formula.format(c=column, p=before), number_format)
            cell.alignment = Alignment(horizontal="right")
    for row, (label, unit, _, number_format, total, note) in rows.items():
        put(sheet, f"B{row}", label)
        put(sheet, f"C{row}", unit, color=GRAY)
        put(sheet, f"Q{row}", note, color=GRAY)
        if total:
            put(sheet, f"P{row}", f"=SUM(D{row}:O{row})", number_format, bold=True)
    for row in (17, 27, 30):
        for column in ["B", "C", *MONTH_COLUMNS, "P"]:
            sheet[f"{column}{row}"].font = font(bold=True)
            sheet[f"{column}{row}"].border = TOTAL

    put(sheet, "B39", "Ends the year empty")
    put(sheet, "D39", f"=ABS(O17)<={at['Tolerance']}")
    put(sheet, "Q39", "No gas is bought that cannot be sold in time.", color=GRAY)
    put(sheet, "B40", "Results table gives the same NPV")
    put(sheet, "D40", f"=ABS(Results!F25-P30)<={at['Tolerance']}")
    put(sheet, "Q40", "The table on Results works NPV out a second way. Both must agree.",
        color=GRAY)  # fmt: skip
    put(sheet, "B42", "All checks", bold=True)
    put(sheet, "D42", '=IF(AND(D35:O38,D39,D40),"OK","PROBLEM")', bold=True)
    for cell in ("D39", "D40", "D42"):
        sheet[cell].alignment = Alignment(horizontal="right")
    bad = PatternFill("solid", bgColor="F8B4B4")
    for checks in ("D35:O38", "D39:D40"):
        first = checks.split(":")[0]
        rule = FormulaRule(formula=[f"NOT({first})"], fill=bad)
        sheet.conditional_formatting.add(checks, rule)
    sheet.conditional_formatting.add("D42", CellIsRule(operator="equal", formula=['"PROBLEM"'],
                                                       fill=bad))  # fmt: skip
    sheet.freeze_panes = "D7"
    print_setup(sheet, "A1:P42")


SIZES = [0.5, 0.75, 1, 1.25, 1.5]  # site sizes in the table, as a share of the capacity input
SPREADS = [0.5, 1, 1.5, 2, 2.5, 3]  # price gaps in the table, in $/MMBtu
SIZE_COLUMNS = [get_column_letter(4 + i) for i in range(len(SIZES))]  # D to H on Results


def npv(at, summer, winter, discounted_in, discounted_out, capacity):
    """NPV as one formula. It works because NPV is a straight line in both prices."""
    return (
        f"{at['MMBtu_per_Bcf']}*({discounted_out}*({winter}-{at['Withdrawal_Cost']})"
        f"-{discounted_in}*({summer}/(1-{at['Fuel_Loss']})+{at['Injection_Cost']})"
        f"-{capacity}*{at['Storage_Fee']}/{at['Months_per_Year']}*Workings!$P$5)"
    )


def build_workings(book, at):
    sheet = new_sheet(
        book, "Workings", "Workings for the Results table and History",
        "The monthly schedule again, once per site size. Speed limits stay the same.",
        {"A": 2, "B": 34, "C": 12, **{c: 9.5 for c in MONTH_COLUMNS}, "P": 13},
    )  # fmt: skip
    month_header(sheet, 4, ["Discounted"])
    put(sheet, "B5", "Discount factor")
    for column in MONTH_COLUMNS:
        put(sheet, f"{column}5", f"=Schedule!{column}29", "0.0000", color="008000")
    put(sheet, "P5", "=SUM(D5:O5)", "0.0000", bold=True)
    put(sheet, "B6", "Injected, from Schedule")
    put(sheet, "B7", "Withdrawn, from Schedule")
    for row, source in ((6, 13), (7, 16)):
        put(sheet, f"C{row}", "Bcf", color=GRAY)
        for column in MONTH_COLUMNS:
            put(sheet, f"{column}{row}", f"=Schedule!{column}{source}", VOLUME, color="008000")
        put(sheet, f"P{row}", f"=SUMPRODUCT(D{row}:O{row},$D$5:$O$5)", VOLUME, bold=True)

    for index, size_column in enumerate(SIZE_COLUMNS):
        top = 9 + 4 * index
        section(sheet, top, 2, LAST + 1, "Site size, and the gas it can fill and empty (Bcf)")
        put(sheet, f"H{top}", f"=Results!{size_column}24", VOLUME, bold=True)
        put(sheet, f"I{top}", f"=MIN(H{top},Schedule!$P$12,Schedule!$P$15)", VOLUME, bold=True)
        for row, label, limit in ((top + 1, "Injected", 12), (top + 2, "Withdrawn", 15)):
            put(sheet, f"B{row}", label)
            put(sheet, f"C{row}", "Bcf", color=GRAY)
            for position, column in enumerate(MONTH_COLUMNS):
                before = MONTH_COLUMNS[position - 1] if position else None
                moved = f"-SUM($D{row}:{before}{row})" if before else ""
                put(sheet, f"{column}{row}",
                    f"=MIN(Schedule!{column}${limit},$I${top}{moved})", VOLUME)  # fmt: skip
            put(sheet, f"P{row}", f"=SUMPRODUCT(D{row}:O{row},$D$5:$O$5)", VOLUME, bold=True)
    sheet.freeze_panes = "D5"
    print_setup(sheet, "A1:P27")


def bar_chart(title, y_title, values, categories, color, number_format):
    chart = BarChart()
    chart.title = title
    chart.y_axis.title = y_title
    chart.add_data(values, from_rows=values.min_row == values.max_row)
    chart.set_categories(categories)
    chart.legend = None
    chart.roundedCorners = False
    chart.gapWidth = 40
    chart.title.overlay = chart.y_axis.title.overlay = False
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.x_axis.tickLblPos = "low"  # keep the labels below negative bars
    chart.y_axis.number_format = chart.x_axis.number_format = number_format
    chart.y_axis.majorGridlines.spPr = GraphicalProperties(
        ln=LineProperties(solidFill="D9DEE5")
    )
    chart.series[0].graphicalProperties.solidFill = color
    chart.series[0].invertIfNegative = False
    return chart


def build_results(book, at):
    sheet = new_sheet(
        book, "Results", "Results", "Millions of U.S. dollars unless a unit says otherwise.",
        {"A": 2, "B": 40, "C": 15, **{c: 13 for c in SIZE_COLUMNS}},
    )  # fmt: skip
    header(sheet, 4, 2, 8, ["Value of one storage year", "$ million"])
    put(sheet, "B5", "Net present value (NPV)", bold=True, size=12)
    put(sheet, "C5", "=Schedule!P30", MONEY, bold=True, size=12)
    put(sheet, "B6", "Total cash before discounting")
    put(sheet, "C6", "=Schedule!P27", MONEY)
    put(sheet, "B7", "NPV before paying the storage fee")
    put(sheet, "C7", "=C5-C12", MONEY)

    section(sheet, 8, 2, 8, "Where the NPV comes from")
    for row, label, source in (
        (9, "Sell gas", 26), (10, "Buy gas to store", 22), (11, "Fuel, injection, withdrawal", 0),
        (12, "Storage fee", 25),
    ):  # fmt: skip
        put(sheet, f"B{row}", label)
        value = (
            f"=SUMPRODUCT(Schedule!D{source}:O{source},Schedule!D29:O29)" if source
            else "=SUMPRODUCT(Schedule!D23:O23+Schedule!D24:O24,Schedule!D29:O29)"
        )  # fmt: skip
        put(sheet, f"C{row}", value, MONEY)

    section(sheet, 13, 2, 8, "What it takes to break even")
    put(sheet, "B14", "Price gap in the inputs, $/MMBtu")
    put(sheet, "C14", f"={at['Winter_Price']}-{at['Summer_Price']}", PRICE)
    put(sheet, "B15", "Gap that covers every cost, $/MMBtu")
    put(sheet, "C15", f'=IF(C17>0,C14-C5/(Workings!P7*{at["MMBtu_per_Bcf"]}),"n/a")', PRICE,
        bold=True)  # fmt: skip
    put(sheet, "B16", "Gap that covers all but the fee, $/MMBtu")
    put(sheet, "C16", f'=IF(C17>0,C14-C7/(Workings!P7*{at["MMBtu_per_Bcf"]}),"n/a")', PRICE)
    put(sheet, "B17", "Gas moved in the year, Bcf")
    put(sheet, "C17", "=Schedule!P16", VOLUME)
    put(sheet, "B18", "What the numbers say", bold=True)
    put(sheet, "C18", '=IF(C5>0,"Worth renting",IF(C7>0,"Fill it if already rented",'
        '"Leave it empty"))', bold=True)  # fmt: skip
    sheet["C18"].alignment = Alignment(horizontal="right")
    put(sheet, "D15", "  Above this gap, renting the site makes money.", color=GRAY)
    put(sheet, "D16", "  Above this gap, filling a site you already rent loses less than an "
        "empty one.", color=GRAY)  # fmt: skip

    header(sheet, 21, 2, 8, ["NPV by price gap and site size, $ million"])
    put(sheet, "B22", "Change the shaded gaps and sizes to test others. The summer price and the "
        "speed limits stay as they are on Inputs.", color=GRAY, italic=True)  # fmt: skip
    put(sheet, "B23", "Site size, share of the capacity input")
    put(sheet, "B24", "Site size, Bcf", bold=True)
    put(sheet, "C24", "Gap, $/MMBtu", bold=True)
    sheet["C24"].alignment = Alignment(horizontal="right")
    for size, column in zip(SIZES, SIZE_COLUMNS):
        cell = put(sheet, f"{column}23", size, "0%")
        if size != 1:  # 100% is the site on Inputs, which the check on Schedule relies on
            mark_input(cell)
        put(sheet, f"{column}24", f"={column}23*{at['Working_Capacity']}", "#,##0.0", bold=True)
        sheet[f"{column}24"].border = Border(bottom=Side(style="thin", color=INK))
    rows = range(25, 26 + len(SPREADS))
    for row in rows:
        if row == 25:
            put(sheet, "B25", "Gap in the inputs", bold=True)
            put(sheet, "C25", "=C14", PRICE, bold=True)
        else:
            put(sheet, f"B{row}", "Test gap")
            mark_input(put(sheet, f"C{row}", SPREADS[row - 26], PRICE))
        for index, column in enumerate(SIZE_COLUMNS):
            work = 10 + 4 * index
            formula = npv(at, at["Summer_Price"], f"({at['Summer_Price']}+$C{row})",
                          f"Workings!$P${work}", f"Workings!$P${work + 1}",
                          f"{column}$24")  # fmt: skip
            put(sheet, f"{column}{row}", f"={formula}", MONEY)
    grid = f"D25:H{rows[-1]}"
    for kind, color in (("greaterThan", "DDF3E4"), ("lessThan", "FBE3DC")):
        sheet.conditional_formatting.add(
            grid, CellIsRule(operator=kind, formula=["0"], fill=PatternFill("solid", bgColor=color))
        )
    end = rows[-1]
    put(sheet, f"B{end + 1}", "A bigger site with the same speed limits may not fill or empty in "
        "one year. You then pay rent on space you cannot use.",
        color=GRAY, italic=True)  # fmt: skip

    schedule = book["Schedule"]
    chart = bar_chart(
        "Gas in storage at the end of each month", "Bcf",
        Reference(schedule, min_col=FIRST, max_col=LAST, min_row=17),
        Reference(schedule, min_col=FIRST, max_col=LAST, min_row=6), BLUE, "0",
    )  # fmt: skip
    chart.x_axis.number_format = "mmm yy"
    chart.width, chart.height = 22, 7
    sheet.add_chart(chart, f"B{end + 3}")
    print_setup(sheet, f"A1:H{end + 18}", "portrait")


def build_history(book, at, years, last_day, released):
    sheet = new_sheet(
        book, "History", "What each past year would have made",
        "Fill the site every summer without knowing the winter price. Same site and same costs as "
        "on Inputs, only the prices change.",
        {"A": 2, "B": 15, **{get_column_letter(c): 7.5 for c in range(3, 15)},
         "O": 10, "P": 10, "Q": 10, "R": 12},
    )  # fmt: skip
    header(sheet, 4, 2, 18, ["Storage year", *MONTHS, "Summer", "Winter", "Gap", "NPV, $ million"],
           wrap=True)  # fmt: skip
    sheet.row_dimensions[4].height = 28
    put(sheet, "B5", "Month number", color=GRAY)
    for index in range(len(MONTHS)):
        column = get_column_letter(3 + index)
        put(sheet, f"{column}5", f"=Schedule!{MONTH_COLUMNS[index]}7", "0", color="008000")
    top = 6
    for row, (label, prices) in enumerate(years.iterrows(), start=top):
        put(sheet, f"B{row}", label, bold=True)
        for index, price in enumerate(prices):
            put(sheet, f"{get_column_letter(3 + index)}{row}", round(float(price), 4), "0.00",
                color="0000FF")  # fmt: skip
        months = at["Injection_Months"]
        put(sheet, f"O{row}", f'=AVERAGEIF($C$5:$N$5,"<="&{months},C{row}:N{row})', PRICE)
        put(sheet, f"P{row}", f'=AVERAGEIF($C$5:$N$5,">"&{months},C{row}:N{row})', PRICE)
        put(sheet, f"Q{row}", f"=P{row}-O{row}", PRICE)
        formula = npv(at, f"O{row}", f"P{row}", "Workings!$P$6", "Workings!$P$7",
                      at["Working_Capacity"])  # fmt: skip
        put(sheet, f"R{row}", f"={formula}", MONEY, bold=True)
    end = top + len(years) - 1
    for offset, (label, function) in enumerate(
        (("Average", "AVERAGE"), ("Middle (median)", "MEDIAN"), ("Best", "MAX"), ("Worst", "MIN")),
        start=1,
    ):
        row = end + offset
        put(sheet, f"B{row}", label, bold=True)
        columns = "OPQR" if function in ("AVERAGE", "MEDIAN") else "QR"
        for column in columns:
            put(sheet, f"{column}{row}", f"={function}({column}{top}:{column}{end})",
                MONEY if column == "R" else PRICE, bold=True)  # fmt: skip
        if offset == 1:
            for column in range(2, 19):
                sheet.cell(row, column).border = TOTAL
    row = end + 5
    put(sheet, f"B{row}", "Years that made money", bold=True)
    put(sheet, f"Q{row}", f'=COUNTIF(R{top}:R{end},">0")', "0", bold=True)
    put(sheet, f"R{row}", f'="of "&COUNT(R{top}:R{end})', bold=True)
    notes = (
        "Prices are monthly averages of EIA's daily Henry Hub spot price (series RNGWHHD, $/MMBtu, "
        "from the API, https://www.eia.gov/opendata/). Market holidays are left out, and so is "
        f"the storage year still in progress. Last price used: {last_day:%B %-d, %Y}, public by "
        f"{released:%B %-d, %Y}. Every complete storage year since {years.index[0][:4]} is "
        "listed. A trader would normally lock in the winter price with futures before buying, so "
        "this shows how the spot price gap turned out, not what a hedged trader earned."
    )
    text_box(sheet, f"B{row + 2}:R{row + 2}", notes, 58)
    chart = bar_chart(
        "NPV of the same site at each year's prices", "$ million",
        Reference(sheet, min_col=18, min_row=top, max_row=end),
        Reference(sheet, min_col=2, min_row=top, max_row=end), ORANGE, "0",
    )  # fmt: skip
    chart.width, chart.height = 27, 7.5
    sheet.add_chart(chart, f"B{row + 4}")
    sheet.freeze_panes = "C6"
    print_setup(sheet, f"A1:R{row + 19}")


def build(years, last_day, released):
    """Return the workbook for a table of monthly prices, one row per storage year."""
    summer = years[MONTHS[:SUMMER_MONTHS]].mean(axis=1).mean()
    winter = years[MONTHS[SUMMER_MONTHS:]].mean(axis=1).mean()
    book = Workbook()
    book.remove(book.active)
    book.properties.creator = book.properties.lastModifiedBy = "Muhammad Rizvi"
    book.properties.title = "Basis: seasonal gas storage valuation"
    at = build_inputs(book, round(float(summer), 2), round(float(winter), 2), len(years))
    build_schedule(book, at)
    build_results(book, at)
    build_history(book, at, years, last_day, released)
    build_workings(book, at)
    book.calculation.fullCalcOnLoad = True
    return book


def saved_years(book):
    """Read the price history back out of a workbook, in the layout of storage_years."""
    rows = book["History"].iter_rows(min_row=6, max_col=2 + len(MONTHS), values_only=True)
    rows = [row[1:] for row in rows if re.fullmatch(r"\d{4}-\d\d", str(row[1]))]
    return pd.DataFrame([row[1:] for row in rows], columns=MONTHS, index=[row[0] for row in rows])


def price_differences(saved, downloaded):
    """Return the months where two price histories disagree or one has no price."""
    both = pd.DataFrame({"workbook": saved.stack(), "download": downloaded.stack()})
    # The workbook keeps 4 decimals, so rounding alone stays under 0.0001.
    return both[~((both["workbook"] - both["download"]).abs() < 0.0001)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=OUTPUT, help="where to save the workbook")
    parser.add_argument(
        "--check", action="store_true",
        help="save nothing, only compare the prices in the workbook with the downloaded ones",
    )  # fmt: skip
    arguments = parser.parse_args()
    output = arguments.output
    try:
        henry_hub = transforms.load(config.SILVER_DIR, ["henry_hub"])["henry_hub"]
    except RuntimeError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    years = storage_years(henry_hub)
    if arguments.check:
        saved = saved_years(load_workbook(output))
        different = price_differences(saved, years)
        if different.empty:
            print(f"{saved.size} monthly prices compared: all match")
            return 0
        print(f"{len(different)} monthly prices differ, in $/MMBtu:")
        print(different.round(4).to_string())
        return 1
    build(years, *price_dates(henry_hub, years)).save(output)
    print(f"Saved {output} with prices for {years.index[0]} to {years.index[-1]}")
    print("Open it in Excel and save it once, so that the file also holds the results.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
