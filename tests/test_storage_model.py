"""Tests for the Excel storage model.

reference() works the same problem out in plain Python, day by day and without
the workbook. The recalculation tests need LibreOffice, and are skipped without it.
"""

import calendar
import re
import shutil
import subprocess

import pandas as pd
import pytest
from openpyxl import load_workbook

import build_storage_model as model

SOFFICE = shutil.which("soffice")
needs_libreoffice = pytest.mark.skipif(SOFFICE is None, reason="LibreOffice is not installed")

BASE = {
    "Summer_Price": 3.0,
    "Winter_Price": 4.0,
    "Working_Capacity": 10,
    "Max_Injection": 0.05,
    "Max_Withdrawal": 0.07,
    "Injection_Months": 7,
    "Storage_Fee": 0.64,
    "Fuel_Loss": 0.0063,
    "Injection_Cost": 0.0082,
    "Withdrawal_Cost": 0.0082,
    "Discount_Rate": 0.08,
    "MMBtu_per_Bcf": 1.037,
}


def days_in_months(year=2027):
    months = [(year, m) for m in range(4, 13)] + [(year + 1, m) for m in range(1, 4)]
    return [calendar.monthrange(*month)[1] for month in months]


def reference(**changes):
    """Return NPV in $ million and month-end gas in Bcf, moving gas one day at a time."""
    i = {**BASE, **changes}
    days = days_in_months()
    summer = sum(days[: i["Injection_Months"]])
    winter = sum(days[i["Injection_Months"] :])
    target = min(
        i["Working_Capacity"], i["Max_Injection"] * summer, i["Max_Withdrawal"] * winter
    )
    gas, npv, closing = 0.0, 0.0, []
    for month, day_count in enumerate(days, start=1):
        cash = -i["Working_Capacity"] * i["Storage_Fee"] / 12
        for _ in range(day_count):
            if month <= i["Injection_Months"]:
                moved = min(i["Max_Injection"], target - gas)
                gas += moved
                bought = moved / (1 - i["Fuel_Loss"])
                cash -= bought * i["Summer_Price"] + moved * i["Injection_Cost"]
            else:
                moved = min(i["Max_Withdrawal"], gas)
                gas -= moved
                cash += moved * (i["Winter_Price"] - i["Withdrawal_Cost"])
        npv += cash * i["MMBtu_per_Bcf"] / (1 + i["Discount_Rate"]) ** (month / 12)
        closing.append(gas)
    return npv, closing


def made_up_years():
    rows = [[3.0] * 7 + [4.0] * 5, [2.0] * 7 + [5.0] * 5, [4.0] * 7 + [2.5] * 5]
    return pd.DataFrame(rows, columns=model.MONTHS, index=["2020-21", "2021-22", "2022-23"])


def made_up_book():
    return model.build(made_up_years(), pd.Timestamp("2023-03-31"), pd.Timestamp("2023-04-05"))


def formulas(book):
    for sheet in book:
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    yield f"{sheet.title}!{cell.coordinate}", cell.value


def input_cell(book, name):
    return book.defined_names[name].attr_text.replace("$", "").removeprefix("Inputs!")


def recalculate(book, folder, **changes):
    """Type the changes into the input cells, calculate, and return the values."""
    for name, value in {**BASE, **changes}.items():
        book["Inputs"][input_cell(book, name)] = value
    folder.mkdir(exist_ok=True)
    book.save(folder / "in.xlsx")
    command = [
        SOFFICE, f"-env:UserInstallation={(folder / 'profile').as_uri()}", "--headless",
        "--convert-to", "xlsx:Calc MS Excel 2007 XML", "--outdir", folder / "out",
        folder / "in.xlsx",
    ]  # fmt: skip
    subprocess.run(command, check=True, capture_output=True, timeout=120)
    return load_workbook(folder / "out" / "in.xlsx", data_only=True)


# Price history


def daily_prices(start, end):
    days = pd.bdate_range(start, end)
    return pd.DataFrame(
        {
            "period_end": days,
            "release_date": days + pd.Timedelta(days=7),
            "price_usd_mmbtu": [float(day.month) for day in days],
            "market_closed": False,
        }
    )


def test_only_complete_storage_years_are_used():
    # January 2020 belongs to 2019-20, which has no April. 2021-22 stops in December.
    prices = daily_prices("2020-01-01", "2021-12-15")
    years = model.storage_years(prices)
    assert list(years.index) == ["2020-21"]
    assert list(years.loc["2020-21"]) == [4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3]
    last_day, released = model.price_dates(prices, years)
    assert last_day == pd.Timestamp("2021-03-31")
    assert released == pd.Timestamp("2021-04-07")


def test_a_month_still_in_progress_does_not_complete_a_year():
    assert model.storage_years(daily_prices("2020-04-01", "2021-03-10")).empty


def test_holiday_copies_and_blank_prices_are_left_out():
    prices = daily_prices("2020-04-01", "2021-04-30")
    prices.loc[0, ["price_usd_mmbtu", "market_closed"]] = [99.0, True]
    prices.loc[1, "price_usd_mmbtu"] = None
    assert model.storage_years(prices).loc["2020-21", "Apr"] == 4


def test_price_check_names_the_months_that_differ():
    saved = made_up_years()
    assert model.price_differences(saved, saved + 0.00005).empty
    downloaded = saved.drop(index="2020-21")
    downloaded.loc["2021-22", "Jun"] = 2.04
    different = model.price_differences(saved, downloaded)
    assert ("2021-22", "Jun") in different.index
    # A year that only one side has is a difference too.
    assert len(different) == 1 + len(model.MONTHS)


# Formulas


def test_formulas_hold_no_hard_coded_numbers():
    """Only 0 and 1 may be typed in a formula, as in 1 - fuel or month + 1."""
    for place, formula in formulas(made_up_book()):
        rest = re.sub(r'"[^"]*"', "", formula)
        rest = re.sub(r"\$?[A-Z]{1,2}\$?\d+", "", rest)  # cell addresses
        assert set(re.findall(r"\d+\.?\d*", rest)) <= {"0", "1"}, f"{place}: {formula}"


def test_committed_workbook_matches_the_script():
    """Rebuild from the prices inside the committed file and compare every cell."""
    committed = load_workbook(model.OUTPUT)
    years = model.saved_years(committed)
    assert len(years) == 16
    rebuilt = model.build(years, pd.Timestamp("2026-03-31"), pd.Timestamp("2026-04-01"))
    assert committed.sheetnames == rebuilt.sheetnames
    for sheet in rebuilt:
        for row in sheet.iter_rows():
            for cell in row:
                assert committed[sheet.title][cell.coordinate].value == cell.value, cell


def test_committed_workbook_has_calculated_results():
    """So that a preview, which does not calculate, still shows numbers."""
    values = load_workbook(model.OUTPUT, data_only=True)
    inputs = {name: values["Inputs"][input_cell(values, name)].value for name in BASE}
    assert values["Results"]["C5"].value == pytest.approx(reference(**inputs)[0])
    assert values["Schedule"]["D42"].value == "OK"


# Results, against the day-by-day reference

CASES = {
    "base": {},
    "higher winter price": {"Winter_Price": 6.5},
    "winter below summer": {"Winter_Price": 2.0},
    "bigger than it can fill": {"Working_Capacity": 20},
    "slow to empty": {"Max_Withdrawal": 0.03},
    "very fast": {"Max_Injection": 1, "Max_Withdrawal": 1},
    "other costs": {"Fuel_Loss": 0.03, "Storage_Fee": 1.2, "Discount_Rate": 0, "MMBtu_per_Bcf": 1},
    "shorter summer": {"Injection_Months": 5},
}


def test_reference_by_hand():
    # One Bcf of 1 million MMBtu, bought at $3 and sold at $4, no costs or discounting.
    free = dict.fromkeys(["Storage_Fee", "Fuel_Loss", "Injection_Cost", "Withdrawal_Cost",
                          "Discount_Rate"], 0)  # fmt: skip
    assert reference(**free, Working_Capacity=1, MMBtu_per_Bcf=1)[0] == pytest.approx(1)


@needs_libreoffice
@pytest.mark.parametrize("changes", CASES.values(), ids=CASES.keys())
def test_workbook_matches_the_reference(changes, tmp_path):
    values = recalculate(made_up_book(), tmp_path, **changes)
    schedule, results, history = values["Schedule"], values["Results"], values["History"]
    npv, closing = reference(**changes)
    assert schedule["D42"].value == "OK"
    assert results["C5"].value == pytest.approx(npv)
    assert [c.value for c in schedule["D17:O17"][0]] == pytest.approx(closing, abs=1e-9)

    # Every cell of the table updates with the inputs.
    now = {**BASE, **changes}
    for row in range(25, 32):
        gap = results[f"C{row}"].value
        for column in "DEFGH":
            size = results[f"{column}24"].value
            assert size == pytest.approx(results[f"{column}23"].value * now["Working_Capacity"])
            case = {**now, "Winter_Price": now["Summer_Price"] + gap, "Working_Capacity": size}
            assert results[f"{column}{row}"].value == pytest.approx(reference(**case)[0])

    # So does every past year, at that year's own prices.
    count = now["Injection_Months"]
    for row, prices in enumerate(made_up_years().to_numpy(), start=6):
        case = {"Summer_Price": prices[:count].mean(), "Winter_Price": prices[count:].mean()}
        assert history[f"R{row}"].value == pytest.approx(reference(**{**now, **case})[0])

    # Selling at the break-even gap gives an NPV of zero.
    winter = now["Summer_Price"] + results["C15"].value
    assert reference(**{**now, "Winter_Price": winter})[0] == pytest.approx(0, abs=1e-9)


@needs_libreoffice
def test_checks_catch_a_broken_schedule(tmp_path):
    book = made_up_book()
    book["Schedule"]["F13"] = 5  # more than the site can inject in June
    values = recalculate(book, tmp_path)
    assert values["Schedule"]["D42"].value == "PROBLEM"
