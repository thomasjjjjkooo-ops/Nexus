from nexus_server.observability import csv_safe_cell


def test_csv_formula_injection_neutralization():
    assert csv_safe_cell(None) == ""
    assert csv_safe_cell("normal-value") == "normal-value"
    assert csv_safe_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert csv_safe_cell("+1+1") == "'+1+1"
    assert csv_safe_cell("-cmd") == "'-cmd"
    assert csv_safe_cell("@SUM(1)") == "'@SUM(1)"
    assert csv_safe_cell("\t=1") == "'\t=1"
    assert csv_safe_cell("\r=1") == "'\r=1"
