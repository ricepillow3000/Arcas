"""AH-375: a balance kept per group in one list (a running balance per account, per customer, an on-hand per pipe) carries
from the group's own row above, never the row above it in the sheet. One cell typed wrong is flagged, with the right value
as the card when the group's own arithmetic proves it: the next row of the group starts from it. A group's last row breaks one
step only, so its balance or its amount could be the slip: flagged with no card (AH-414). Synthetic sheets only (shapes of
real posted ledgers)."""
from test_balance_fix_card import card, scanned

HEAD = ["Account", "Txn", "Date", "Balance"]
MOVES = {"A": [100, 200, 300, -400, 50], "B": [50, 100, 150, -200, 25], "C": [10, 20, 30, -40, 5]}


def blocks(plant=None, moves=MOVES):
    """Each account in its own block of rows; plant = (account, k, value)."""
    grid = [HEAD]
    for a, ms in moves.items():
        bal = 0
        for k, m in enumerate(ms):
            bal += m
            grid.append([f"Account {a}", m, f"3/{19 + k}/2021", plant[2] if plant and plant[:2] == (a, k) else bal])
    return grid


def mixed(plant=None):
    """The same accounts, one row of each in turn."""
    grid, bal = [HEAD], dict.fromkeys(MOVES, 0)
    for k in range(5):
        for a, ms in MOVES.items():
            bal[a] += ms[k]
            grid.append([f"Account {a}", ms[k], f"3/{19 + k}/2021", plant[2] if plant and plant[:2] == (a, k) else bal[a]])
    return grid


def flagged(rows):
    return {i: r for i, r in enumerate(rows) if r["severity"] in ("Medium", "High")}


def test_a_balance_typed_wrong_inside_an_account_block_is_flagged_with_the_value_its_account_carries():
    t, rows = scanned(blocks(("A", 2, 660)))
    assert list(flagged(rows)) == [2]
    assert rows[2]["likely"] == {"Balance": 600}
    assert [c["new"] for c in card(t, rows, 2)["changes"]] == ["600"]


def test_a_balance_typed_wrong_among_interleaved_accounts_is_flagged_with_the_value_its_account_carries():
    t, rows = scanned(mixed(("B", 1, 880)))
    assert list(flagged(rows)) == [4]
    assert rows[4]["likely"] == {"Balance": 150}
    assert [c["new"] for c in card(t, rows, 4)["changes"]] == ["150"]


def test_the_last_row_of_an_account_is_flagged_with_no_card_since_its_amount_could_be_the_slip():
    t, rows = scanned(mixed(("C", 4, 99)))
    assert list(flagged(rows)) == [14]
    assert not rows[14].get("likely") and card(t, rows, 14)["changes"] == []
    assert "no row below it in the group shows whether it or its amount is wrong" in rows[14]["reason"]


def amount_typo_on_the_last_row():
    """AH-414: accounts A and B in turn; B's last Amount typed 52 for 25 under its right Balance 425."""
    grid, bal = [["Account", "Date", "Amount", "Balance"]], {"A": 0, "B": 0}
    for k, (a, m) in enumerate([("A", 100), ("B", 200), ("A", 50), ("B", 70), ("A", 30), ("B", 40), ("A", 20), ("B", 90), ("A", 60), ("B", 25)]):
        bal[a] += m
        grid.append([a, f"2024-03-{k + 1:02d}", 52 if k == 9 else m, bal[a]])
    return grid


def test_an_amount_typed_wrong_on_a_groups_last_row_is_flagged_but_its_right_balance_is_never_rewritten():
    t, rows = scanned(amount_typo_on_the_last_row())
    assert list(flagged(rows)) == [9]
    assert not rows[9].get("likely") and card(t, rows, 9)["changes"] == []
    said = card(t, rows, 9)["explanation"]
    assert "the row below" not in said and "the row below" not in rows[9]["reason"].split(", and ")[-1]


def test_the_pane_writes_nothing_for_a_groups_last_row_even_beside_a_value():
    t, rows = scanned(mixed(("C", 4, 99)))
    rows = [*rows[:14], {**rows[14], "likely": {"Balance": 25}}]
    assert card(t, rows, 14)["changes"] == []


def test_a_clean_list_of_accounts_flags_nothing():
    assert not flagged(scanned(blocks())[1]) and not flagged(scanned(mixed())[1])


def test_a_second_break_in_the_accounts_is_a_movement_nobody_can_prove_so_nothing_is_said():
    grid = mixed(("B", 1, 880))
    grid[3][3] += 7
    assert not flagged(scanned(grid)[1])


PIPES = [["Day", "Pipe", "In", "Out", "On hand"], [1, "Pipe A", 100, 0, 100], [1, "Pipe B", 100, 0, 100], [2, "Pipe A", 0, 75, 25],
         [3, "Pipe A", 0, 20, 15], [3, "Pipe B", 0, 20, 80]]


def test_two_pipes_in_one_five_row_list_catch_the_one_on_hand_that_is_not_the_pipes_own_stock():
    t, rows = scanned(PIPES)
    assert list(flagged(rows)) == [3]
    assert not rows[3].get("likely") and card(t, rows, 3)["changes"] == []  # Pipe A's last row: Out 20 could be the slip (AH-414)


def test_a_list_where_only_one_group_shows_the_rule_is_left_to_the_balance_check_of_the_whole_list():
    grid = [["Day", "Pipe", "In", "Out", "On hand"], [1, "Pipe A", 100, 0, 100], [2, "Pipe A", 0, 75, 25], [3, "Pipe A", 0, 20, 5],
            [4, "Pipe A", 0, 5, 99], [1, "Pipe B", 100, 0, 100]]
    assert not flagged(scanned(grid)[1])


def test_a_tiny_list_where_the_row_above_in_the_group_started_again_is_neither_flagged_nor_given_a_card():
    grid = [["Day", "Pipe", "In", "Out", "On hand"], [1, "Pipe A", 100, 0, 100], [2, "Pipe A", 30, 0, 30], [3, "Pipe A", 0, 20, 15],
            [1, "Pipe B", 100, 0, 100], [2, "Pipe B", 0, 20, 80], [3, "Pipe B", 0, 20, 60], [1, "Pipe C", 10, 0, 10], [2, "Pipe C", 5, 0, 15]]
    rows = scanned(grid)[1]
    assert not flagged(rows) and not any(r.get("likely") for r in rows)


def poster(flip=(2,), rows=8, extra=0):
    """A short cash book: credits add, debits take away. A row in `flip` adds its debit instead, and every row below carries on from that."""
    grid, bal = [["Date", "Item", "Debit", "Credit", "Balance"], ["2/28/2015", "Initial Deposit", 0.0, 5.0, 5.0]], 5.0
    for k, (debit, credit) in enumerate([(12.0, 0.0), (0.0, 2.0), (0.0, 3.0), (0.0, 4.0), (0.0, 1.0), (0.0, 6.0), (0.0, 7.0)][:rows - 1], 2):
        bal += (credit or 0) + (debit or 0) * (1 if k in flip else -1) + (extra if k == 2 else 0)
        grid.append([f"3/{k}/2015", f"Entry {k}", debit, credit, bal])
    return grid


def test_a_debit_that_raises_the_balance_where_every_other_debit_takes_it_off_is_flagged_with_no_card():
    t, rows = scanned(poster())
    assert list(flagged(rows)) == [1]
    assert "Debit" in rows[1]["reason"] and not rows[1].get("likely")
    assert card(t, rows, 1)["changes"] == []


def test_a_cash_book_whose_debits_all_take_the_balance_off_flags_nothing():
    assert not flagged(scanned(poster(flip=()))[1])


def test_a_second_break_in_the_cash_book_is_no_sign_slip():
    grid = poster()
    grid[4][4] += 1
    assert not flagged(scanned(grid)[1])


def test_a_cash_book_of_too_few_credits_to_show_its_rule_flags_nothing():
    grid = poster(rows=5)
    grid[-1][3], grid[-1][4] = 0.0, grid[-2][4]
    assert not flagged(scanned(grid)[1])



def test_a_balance_that_jumps_by_an_amount_that_is_not_twice_a_part_of_its_row_is_no_sign_slip():
    assert not flagged(scanned(poster(flip=(), extra=1))[1])


def test_a_code_that_stays_the_same_inside_each_group_is_no_balance_to_carry():
    grid = [["Group", "Code", "Fee", "Memo"]]
    for a, code in (("A", 10.5), ("B", 20.5), ("C", 30.5)):
        grid += [[f"Group {a}", code, 7 if k == 0 else 0, f"memo {a}{k}"] for k in range(4)]
    grid[4][1] = 10.7
    assert not flagged(scanned(grid)[1])


def test_slips_in_most_of_the_accounts_are_a_list_that_does_not_carry_not_slips():
    grid = blocks(("A", 2, 660))
    for a, at in (("B", 7), ("C", 12)):
        grid[at][3] += 17
    assert not flagged(scanned(grid)[1])


def test_the_pane_writes_nothing_for_a_group_balance_where_the_group_does_not_prove_it():
    t, rows = scanned(mixed(("B", 1, 880)))
    said = "Balance 880 does not follow the row above in its group: Balance 50 + Txn = 150 (Account Account B), where it does on 9 of 12 rows"
    assert card(t, rows, 4, said)["changes"] == []


def test_two_amounts_of_one_account_typed_in_each_others_rows_get_no_balance_card_but_both_readings():
    # AH-444: the group's two-witness card, like `carried`'s, is a question where two of its rows' amounts exchanged explain it
    grid = mixed()
    grid[7][1], grid[10][1] = grid[10][1], grid[7][1]  # Account A's Txn 300 and -400 (its 3rd and 4th rows) trade rows
    t, rows = scanned(grid)
    said = " ".join(r["reason"] for r in rows)
    assert "Txn -400 and 300 are typed in each other's rows of the group" in said, said
    assert not any(r.get("likely") for r in rows) and all(card(t, rows, k)["changes"] == [] for k in flagged(rows))


def sided(unused, bad_at=13):
    bal, grid, k = {"A": 1000, "B": 2000, "C": 3000}, [["Date", "Account", "Debit", "Credit", "Balance"]], 0
    for rnd in range(10):
        for acct in "ABC":
            k += 1
            amount = 100 + 37 * k % 400 + rnd
            bal[acct] += amount if k % 2 == 0 else -amount
            grid.append([f"2026-01-{k % 28 + 1:02d}", acct, amount if k % 2 == 0 else unused, unused if k % 2 == 0 else amount,
                         bal[acct] + (90 if k == bad_at + 1 else 0)])
    return grid


def test_a_wrong_balance_among_interleaved_accounts_is_flagged_whether_the_unused_side_is_zero_or_blank():
    for unused in (0, ""):
        _, rows = scanned(sided(unused))
        assert 13 in flagged(rows) and "does not follow the row above in its group" in rows[13]["reason"], repr(unused)


def test_a_group_row_with_both_sides_blank_moves_nothing_and_judges_no_balance():
    bal, grid, k = {"A": 1000, "B": 2000, "C": 3000}, [["Date", "Account", "Debit", "Credit", "Balance"]], 0
    for rnd in range(10):
        for acct in "ABC":
            k += 1
            amount = 100 + 37 * k % 400 + rnd
            if k == 14:
                grid.append([f"2026-01-{k % 28 + 1:02d}", acct, "", "", bal[acct] + 90])
                continue
            bal[acct] += amount if k % 2 == 0 else -amount
            grid.append([f"2026-01-{k % 28 + 1:02d}", acct, amount if k % 2 == 0 else "", "" if k % 2 == 0 else amount, bal[acct]])
    _, rows = scanned(grid)
    assert 13 not in flagged(rows)
