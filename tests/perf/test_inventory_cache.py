"""The parsed workbook is cached per file change and handed out as a copy."""

import pandas as pd

import src.store.data as data
from src.store.data import COLUMNS, load_inventory_data, save_inventory_data


def _count_parses(monkeypatch) -> list:
    calls: list = []
    real = pd.read_excel

    def counting(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(data.pd, "read_excel", counting)
    return calls


def test_unchanged_file_is_parsed_once(temp_env, monkeypatch):
    data.invalidate_inventory_cache()
    calls = _count_parses(monkeypatch)

    first = load_inventory_data()
    second = load_inventory_data()

    assert len(calls) == 1
    pd.testing.assert_frame_equal(first, second)


def test_caller_mutation_does_not_leak_into_the_cache(temp_env, monkeypatch):
    data.invalidate_inventory_cache()
    first = load_inventory_data()
    original = first.loc[0, COLUMNS["tenemos"]]
    first.loc[0, COLUMNS["tenemos"]] = original + 99

    assert load_inventory_data().loc[0, COLUMNS["tenemos"]] == original


def test_save_makes_the_next_read_parse_again(temp_env, monkeypatch):
    data.invalidate_inventory_cache()
    df = load_inventory_data()
    calls = _count_parses(monkeypatch)
    df.loc[0, COLUMNS["tenemos"]] = df.loc[0, COLUMNS["tenemos"]] + 1

    save_inventory_data(df)
    reread = load_inventory_data()

    assert len(calls) == 1
    assert reread.loc[0, COLUMNS["tenemos"]] == df.loc[0, COLUMNS["tenemos"]]


def test_external_edit_is_picked_up(temp_env):
    data.invalidate_inventory_cache()
    xlsx = data.resolve_xlsx_path()
    load_inventory_data()

    edited = pd.read_excel(xlsx, engine="openpyxl")
    edited.loc[0, COLUMNS["tenemos"]] = edited.loc[0, COLUMNS["tenemos"]] + 7
    edited.to_excel(xlsx, index=False, engine="openpyxl")  # the household saving in Excel

    assert load_inventory_data().loc[0, COLUMNS["tenemos"]] == edited.loc[0, COLUMNS["tenemos"]]
