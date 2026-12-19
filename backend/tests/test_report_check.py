from report_check import ungrounded_figures, figures_note

ROWS = [{"cat": "cool_stuff", "revenue": 40981.48, "avg": 577.2}, {"cat": "pcs", "revenue": 4792.0, "avg": 599.0}]


def test_figures_from_results_pass():
    t = "cool_stuff made $40,981.48 at an average of $577.20. pcs made $4,792."
    assert ungrounded_figures(t, ROWS) == []


def test_column_totals_are_accepted():
    assert ungrounded_figures("Together that is $45,773.48 of revenue.", ROWS) == []


def test_invented_figures_are_flagged():
    t = "Expanding SKUs unlocks $8,190 to $12,280 in monthly value. Revenue was $40,981.48."
    assert ungrounded_figures(t, ROWS) == ["$8,190", "$12,280"]


def test_marked_estimates_are_not_flagged():
    t = "This could add an estimated $9,150 (assumption: linear growth)."
    assert ungrounded_figures(t, ROWS) == []


def test_unknown_rows_means_no_claim():
    assert ungrounded_figures("It made $999,999.", None) == []
    assert ungrounded_figures("It made $999,999.", []) == []
    assert figures_note("All good, $40,981.", ROWS) == ""


def test_note_text_lists_the_figures():
    assert "$15,000" in figures_note("Captures $15,000 of spend.", ROWS)
