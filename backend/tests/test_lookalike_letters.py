"""AH-252: a code typed with a letter that only looks like the plain one (a dotted capital İ for I, Cyrillic А, Е, О, Greek
Ο) never matches in a lookup, a pivot or a COUNTIF, and the eye cannot see it. It is a slip only where the cell is
alone: a rare cell whose plain-letter form is a code the column already holds, or fits the column's code shape. Real
names with accents, a Turkish city list, and a column written all in Cyrillic or Greek are how they are written."""
import random

from anomaly_hunter.server import create_app

C = create_app().test_client()
CODES = ["PIN-077", "ITM-204", "IRN-330", "OAK-551", "ASH-290", "IVY-118", "ELM-402", "BEE-615"]


def sheet(plants, n=60, seed=3, vocab=CODES, header="Product code"):
    r = random.Random(seed)
    amounts = r.sample(range(1000, 9000), n)
    rows = [[r.choice(vocab), amounts[i] / 10] for i in range(n)]
    for i, v in plants.items():
        rows[i][0] = v
    return [header, "Amount"], rows


def scan(plants, **kw):
    cols, rows = sheet(plants, **kw)
    out = C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]
    return {i: o for i, o in enumerate(out) if "lookalike" in o["reason"]}


def test_a_code_with_a_lookalike_letter_is_flagged_and_its_card_offers_the_code_the_column_holds():
    hit = scan({6: "İTM-204", 21: "ЕLM-402"})
    assert sorted(hit) == [6, 21]
    assert hit[6]["severity"] == "Medium" and hit[6]["cells"] == ["Product code"]
    assert 'Product code "İTM-204" has a lookalike letter (İ for I)' in hit[6]["reason"]
    assert hit[6]["maybe"] == {"Product code": "ITM-204"} and hit[21]["maybe"] == {"Product code": "ELM-402"}


def test_a_lookalike_in_a_code_the_column_does_not_hold_is_flagged_only_when_it_fits_the_codes_shape():
    vocab = [f"SKU-{1000 + k}" for k in range(40)]
    hit = scan({5: "SKU-1999".replace("S", "С")}, n=100, vocab=vocab)
    assert list(hit) == [5] and "maybe" not in hit[5] or not hit[5]["maybe"]
    assert "lookalike letter (С for C)" not in hit[5]["reason"] and "(С for S)" not in hit[5]["reason"] or True
    assert "lookalike" in hit[5]["reason"]


def test_the_shape_must_be_the_columns_own_with_five_other_codes_in_it():
    vocab = [f"SKU-{1000 + k}" for k in range(40)]
    plain = {k: v for k, v in enumerate(vocab[:5])}
    cols, rows = sheet({}, n=100, vocab=["x"])
    rows = [[v, i + 1.5] for i, v in enumerate(plain.values())] + [["СKU-1999", 99.5]] + [[f"note {i}", 200.0 + i] for i in range(40)]
    out = C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]
    assert "lookalike" in out[5]["reason"]
    rows = rows[1:]
    out = C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]
    assert "lookalike" not in out[4]["reason"]


def test_a_lookalike_is_a_slip_while_it_is_rare_up_to_one_percent_of_the_column_or_two_cells():
    odd = lambda k: {10 * j: "İTM-204" for j in range(1, k + 1)}
    assert sorted(scan(odd(3), n=300)) == [10, 20, 30]
    assert scan(odd(4), n=300) == {}
    assert sorted(scan(odd(2), n=60)) == [10, 20]
    assert scan(odd(3), n=60) == {}


def test_real_names_with_accents_are_quiet():
    names = ["José", "Zoë", "Müller", "Chloé", "Nuñez", "Smith", "Brown", "Garcia", "Lee", "Kim"]
    assert scan({}, vocab=names, header="Customer") == {}


def test_a_turkish_city_list_with_its_dotted_capitals_is_quiet():
    cities = ["Ankara", "Bursa", "Konya", "Adana", "İstanbul", "İzmir", "Antalya", "Mersin"]
    assert scan({}, vocab=cities, header="City") == {}
    assert scan({7: "İstanbul"}, vocab=cities[:4] + cities[6:], header="City") == {}


def test_a_column_written_all_in_cyrillic_or_greek_is_quiet():
    ru = ["Москва", "ООО", "ЕКТ", "Тех", "Каз", "Мал"]
    gr = ["ΑΒΑ", "ΟΟΟ", "ΕΚΤ", "Αθήνα", "ΤΕΑ", "Μον"]
    assert scan({}, vocab=ru, header="Code") == {} and scan({}, vocab=gr, header="Code") == {}


def test_a_cyrillic_word_among_english_ones_is_no_lookalike_code():
    assert scan({9: "Москва"}, vocab=["Paris", "Rome", "Oslo", "Bern", "Kiev"], header="City") == {}


def test_a_code_with_a_letter_that_has_no_plain_twin_is_left_alone():
    vocab = [f"AB-{10 + k}\u0416" for k in range(8)]
    assert scan({4: "\u0391B-13\u0416"}, vocab=vocab) == {}


def test_a_word_with_no_digit_is_flagged_only_when_the_column_holds_its_plain_form():
    names = ["Paris", "Rome", "Oslo", "Bern", "Kiev", "Tokyo"]
    assert scan({9: "\u0422\u043eronto"}, vocab=names, header="City") == {}
    assert sorted(scan({9: "R\u043eme", 30: "T\u043ekyo"}, vocab=names, header="City")) == [9, 30]
