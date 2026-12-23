from openpyxl import Workbook, load_workbook

from bom_enricher.comparison import compare_workbooks, load_rulebook


def _write_book(path, sheet_name, headers, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_name
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    workbook.save(path)
    workbook.close()


def _source_files(tmp_path):
    customer = tmp_path / "BOM_Malzeme_Listesi.xlsx"
    erp = tmp_path / "Kitap1.xlsx"
    rules = tmp_path / "Malzeme_Tipleri.xlsx"
    _write_book(customer, "BOM", ["Part Number", "Value"], [
        ["CAP-001", "10uF 50V 1206"],
        ["RES-002", None],
        ["CON-003", "2 pin connector TH"],
        ["ONLY-CUSTOMER", "SMD 0603"],
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part"], [
        [" cap-001 ", "SMD 0805 Package, 10uF, 25V", "S", "CAP", "C1"],
        ["RES-002", "SMD 0603 Package, 10k, 1%", "S", "RES", "R1"],
        ["CON-003", "TH 2 pin connector", "S", "CON", "J1"],
        ["ONLY-ERP", "SMD 0603 Package, 1k, 1%", "S", "RES", "R2"],
    ])
    _write_book(rules, "BİRLEŞTİRİLMİŞ", [
        "MALZEME TİPİ", "ÖZELLİK (ATTRIBUTE)", "ÖZELLİK AÇIKLAMASI", "VALUE",
        "VALUE AÇIKLAMASI", "LANGU", "SIRALAMA (SORTNO)", "PREFIX", "SUFFIX",
    ], [
        ["CAP", 1, "Mounting", "S", "SMD", "T", 0, "CAP", None],
        ["CAP", 1, "Mounting", "T", "TH", "T", 0, "CAP", None],
        ["CAP", 105, "Package", "S3", "0805 Package,", "T", 10, None, None],
        ["CAP", 16, "Value Capacitors", "A1", "10uF,", "T", 20, None, None],
        ["CAP", 10, "Voltage", "C7", "25V,", "T", 30, None, None],
        ["CAP", 10, "Voltage", "D0", "50V,", "T", 30, None, None],
        ["RES", 1, "Mounting", "S", "SMD", "T", 10, "RES", None],
        ["RES", 1, "Mounting", "T", "TH", "T", 10, "RES", None],
        ["RES", 2, "Package", "S3", "0603 Package,", "T", 20, None, None],
        ["RES", 15, "Value Resistors", "R0", "10k,", "T", 30, None, None],
        ["RES", 4, "Tolerance", "F", 0.01, "T", 40, None, None],
        ["CON", 1, "Mounting", "T", "TH", "T", 0, "CON", None],
        ["CON", 1, "Mounting", "S", "SMD", "T", 0, "CON", None],
        ["CON", 41, "Pin Number", 2, "2 pin,", "T", 20, None, None],
        ["RES", 7, "Q", "YA", "Yageo", "T", 80, "-", None],
    ])
    return customer, erp, rules


def test_loads_every_rule_dimension_from_combined_sheet(tmp_path):
    _, _, rules_path = _source_files(tmp_path)

    rules = load_rulebook(rules_path)

    assert "cap" in rules.by_type_attribute
    assert "package" in rules.by_type_attribute["cap"]
    assert any(entry.prefix == "CAP" and entry.sort_order == "0" for entry in rules.entries)
    assert any(entry.language == "T" for entry in rules.entries)
    assert any(entry.value == "YA" and entry.prefix == "-" for entry in rules.entries)
    assert all(entry.suffix == "" for entry in rules.entries)


def test_comparison_reports_missing_conflicting_blank_and_mounting_mismatch(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    output = tmp_path / "Hata_ve_Kiyaslama_Raporu.xlsx"

    result = compare_workbooks(customer, erp, rules, output)

    assert result.total_part_count == 5
    rows = {row["Part Number"].strip(): row for row in result.rows}
    assert "Açıklama Çelişkisi" in rows["CAP-001"]["Hata/Uyarı Durumu"]
    assert "Müşteri verisi boş, ERP verisi kullanılabilir" in rows["RES-002"]["Hata/Uyarı Durumu"]
    assert "TH/SMD ile Description montaj tipi çelişkisi" in rows["CON-003"]["Hata/Uyarı Durumu"]
    assert "Sistemde Yok" in rows["ONLY-CUSTOMER"]["Hata/Uyarı Durumu"]
    assert "Sistemde Yok" in rows["ONLY-ERP"]["Hata/Uyarı Durumu"]
    workbook = load_workbook(output, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        assert [cell.value for cell in sheet[1]] == [
            "Durum", "Müşteri Part Number", "ERP Part Number", "Müşteri Qty", "ERP Qty", "Müşteri Value", "ERP Description", "Müşteri TH/SMD", "ERP TH/SMD", "Kaynak Kart / BOM", "Müşteri Referans", "ERP Referans", "Hata/Uyarı Durumu"
        ]
        assert sheet.max_row == 6
    finally:
        workbook.close()


def test_duplicate_part_numbers_are_reported_without_cartesian_merge(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value"], [
        ["CAP-001", "10uF 50V"], ["CAP-001", "10uF 50V"]
    ])
    output = tmp_path / "duplicates.xlsx"

    result = compare_workbooks(customer, erp, rules, output)

    duplicate = next(row for row in result.rows if row["Part Number"] == "CAP-001")
    assert "yinelenen Part Number" in duplicate["Hata/Uyarı Durumu"]
    assert sum(row["Part Number"] == "CAP-001" for row in result.rows) == 1


def test_detects_header_after_title_rows_and_rejects_missing_required_sheet(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Müşteri BOM listesi"], [])
    workbook = load_workbook(customer)
    sheet = workbook.active
    sheet.append(["Ürün Kodu", "Value"])
    sheet.append(["C-1", "1uF 50V"])
    workbook.save(customer)
    workbook.close()

    result = compare_workbooks(customer, erp, rules, tmp_path / "header.xlsx")

    assert any(row["Part Number"] == "C-1" for row in result.rows)


def test_customer_code_column_with_unfamiliar_heading_is_inferred_from_values(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Müşteri özel alanı", "Value"], [["CUSTOM-10001", "1uF"]])

    result = compare_workbooks(customer, erp, rules, tmp_path / "inferred.xlsx")

    assert any(row["Part Number"] == "CUSTOM-10001" for row in result.rows)


def test_description_values_are_checked_against_inferred_component_type(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Part"], [
        ["cap-001", "SMD 0805 Package, 10k, 25V", "S", "C1"]
    ])

    result = compare_workbooks(customer, erp, rules, tmp_path / "property-mismatch.xlsx")

    row = next(row for row in result.rows if row["Part Number"].strip() == "CAP-001")
    assert "Description sözlük uyumsuzluğu" in row["Hata/Uyarı Durumu"]


def test_description_attribute_order_uses_sortno_from_dictionary(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part"], [
        ["CAP-001", "50V 10uF 0805 Package SMD", "S", "CAP", "C1"]
    ])

    result = compare_workbooks(customer, erp, rules, tmp_path / "sort-order.xlsx")

    row = next(row for row in result.rows if row["Part Number"] == "CAP-001")
    assert "SORTNO sırasıyla uyuşmuyor" in row["Hata/Uyarı Durumu"]


def test_unresolved_material_type_is_not_reported_as_fully_validated(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD"], [
        ["cap-001", "SMD 0805 Package", "S"]
    ])

    result = compare_workbooks(customer, erp, rules, tmp_path / "unknown-type.xlsx")

    row = next(row for row in result.rows if row["Part Number"].strip() == "CAP-001")
    assert "Malzeme tipi belirlenemedi" in row["Hata/Uyarı Durumu"]


def test_value_valid_for_selected_type_is_not_flagged_for_other_type_attributes(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    workbook = load_workbook(rules)
    sheet = workbook["BİRLEŞTİRİLMİŞ"]
    sheet.append(["CAP", 100, "Finish", "STD", "Standard", "T", 90, None, None])
    sheet.append(["DIO", 12, "Size Capacitor", "S", "Standard", "T", 30, None, None])
    workbook.save(rules)
    workbook.close()
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part"], [
        ["CAP-001", "SMD 0805 Package, Standard", "S", "CAP", "C1"]
    ])

    result = compare_workbooks(customer, erp, rules, tmp_path / "valid-overlap.xlsx")

    row = next(row for row in result.rows if row["Part Number"].strip() == "CAP-001")
    assert "Description sözlük uyumsuzluğu" not in row["Hata/Uyarı Durumu"]


def test_punctuation_insensitive_part_number_matching(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value"], [
        ["RC0603FR-0710KL", "10k 1% 0603"]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type"], [
        ["RC0603FR0710KL", "SMD 0603 Package, 10k, 1%", "S", "RES"]
    ])
    output = tmp_path / "punct.xlsx"
    result = compare_workbooks(customer, erp, rules, output)
    # They should match without generating "Sistemde Yok"
    assert not any("Sistemde Yok" in row.get("Hata/Uyarı Durumu", "") for row in result.rows)


def test_qty_mismatch_reported(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Qty"], [
        ["SYN-001", "10k", 10]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Qty"], [
        ["SYN-001", "10k", "S", 5]
    ])
    output = tmp_path / "qty.xlsx"
    result = compare_workbooks(customer, erp, rules, output)
    row = next(r for r in result.rows if "SYN-001" in r["Part Number"])
    assert "Miktar Uyuşmazlığı" in row["Hata/Uyarı Durumu"]
    assert "Müşteri: 10" in row["Hata/Uyarı Durumu"]
    assert "ERP: 5" in row["Hata/Uyarı Durumu"]


def test_customer_th_smd_mismatch_with_erp(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Montaj Tipi"], [
        ["SYN-002", "Connector", "TH"]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD"], [
        ["SYN-002", "Connector", "S"]
    ])
    output = tmp_path / "mounting.xlsx"
    result = compare_workbooks(customer, erp, rules, output)
    row = next(r for r in result.rows if "SYN-002" in r["Part Number"])
    assert "Montaj Tipi Çelişkisi" in row["Hata/Uyarı Durumu"]


def test_semantic_equivalence_100nf_equals_0_1uf(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value"], [
        ["CAP-100N", "100nF 50V 0805"]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type"], [
        ["CAP-100N", "SMD 0805 Package, 0.1uF, 50V", "S", "CAP"]
    ])
    output = tmp_path / "semantic_eq.xlsx"
    result = compare_workbooks(customer, erp, rules, output)
    # Equivalent 100nF and 0.1uF with same 50V and 0805 should NOT trigger Açıklama Çelişkisi
    row = next((r for r in result.rows if "CAP-100N" in r["Part Number"]), None)
    if row:
        assert "Açıklama Çelişkisi" not in row.get("Hata/Uyarı Durumu", "")


def test_semantic_voltage_contradiction(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value"], [
        ["CAP-DIFF", "100nF 50V 0805"]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type"], [
        ["CAP-DIFF", "SMD 0805 Package, 100nF, 25V", "S", "CAP"]
    ])
    output = tmp_path / "volt_diff.xlsx"
    result = compare_workbooks(customer, erp, rules, output)
    row = next(r for r in result.rows if "CAP-DIFF" in r["Part Number"])
    assert "Voltaj farklı" in row["Hata/Uyarı Durumu"]


def test_refdes_pairing_for_different_part_numbers(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Designator", "Qty"], [
        ["SAMSUNG-CAP-0603", "2.2nF 50V 0603", "C7", 1]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part", "Qty"], [
        ["YAGEO-CAP-0805", "SMD 0805 Package, 2.2nF, 200V", "S", "CAP", "C7", 1]
    ])
    output = tmp_path / "refdes_pair.xlsx"
    result = compare_workbooks(customer, erp, rules, output)

    # Should be paired into a single row instead of two "Sistemde Yok" rows
    row = next((r for r in result.rows if "SAMSUNG-CAP-0603" in r["Part Number"]), None)
    assert row is not None
    assert "YAGEO-CAP-0805" in row["Part Number"]
    assert "Part Number farklı" in row["Hata/Uyarı Durumu"]
    assert "Sistemde Yok" not in row["Hata/Uyarı Durumu"]


def test_erp_multi_code_sibling_filtering(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Designator", "Qty"], [
        ["CL21B104KBCNNNC", "100nF 50V 0805", "C10", 1]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part", "Qty"], [
        ["CL21B104KBCNNNC 885012207098 CC0805KRX7R9BB104", "SMD 0805 Package, 100nF, 50V", "S", "CAP", "C10", 1]
    ])
    output = tmp_path / "multi_code.xlsx"
    result = compare_workbooks(customer, erp, rules, output)

    # Sibling codes should NOT produce false "Sistemde Yok" rows
    sistemde_yok = [r for r in result.rows if "Sistemde Yok" in r.get("Hata/Uyarı Durumu", "")]
    assert len(sistemde_yok) == 0


def test_refdes_pairing_without_issues_produces_clean_row(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Designator", "Qty"], [
        ["SAMSUNG-CAP-0805", "10uF 50V 0805", "C2", 1]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Part", "Qty"], [
        ["YAGEO-CAP-0805", "SMD 0805 Package, 10uF, 50V", "S", "CAP", "C2", 1]
    ])
    output = tmp_path / "clean_alt.xlsx"
    result = compare_workbooks(customer, erp, rules, output)

    # Identical technical specs on same RefDes means successful alternative - marked UYGUN without errors!
    row = next(r for r in result.rows if "SAMSUNG-CAP-0805" in r["Part Number"] or "YAGEO-CAP-0805" in r["Part Number"])
    assert row["Durum"] == "UYGUN"
    assert row["Hata/Uyarı Durumu"] == ""


def test_description_matching_when_customer_part_number_missing(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    # Müşteri dosyasında Part Number sütunu boş, fakat Value alanı ERP Description ile birebir aynı:
    _write_book(customer, "BOM", ["Part Number", "Value", "Qty"], [
        [None, "TH 2 pin connector", 3]
    ])
    _write_book(erp, "Malzemeler", ["Part Number", "Description", "TH/SMD", "Material Type", "Qty"], [
        ["CON-SPECIAL-01", "TH 2 pin connector", "T", "CON", 3]
    ])
    output = tmp_path / "desc_match.xlsx"
    result = compare_workbooks(customer, erp, rules, output)

    row = next(r for r in result.rows if "CON-SPECIAL-01" in r["Part Number"])
    assert "Part Number eksik" in row["Hata/Uyarı Durumu"]
    assert "Sistemde Yok" not in row["Hata/Uyarı Durumu"]
    assert str(row["Müşteri Qty"]) == "3"
    assert str(row["ERP Qty"]) == "3"


def test_customer_item_without_part_number_missing_in_erp(tmp_path):
    customer, erp, rules = _source_files(tmp_path)
    _write_book(customer, "BOM", ["Part Number", "Value", "Designator", "Qty"], [
        [None, "Özel Üretim Braket", "BRK1", 2]
    ])
    output = tmp_path / "cust_no_pn.xlsx"
    result = compare_workbooks(customer, erp, rules, output)

    row = next(r for r in result.rows if "BRK1" in r["Part Number"])
    assert "Sistemde Yok: ERP dosyasında bulunamadı" in row["Hata/Uyarı Durumu"]
    assert "Part Number eksik" in row["Hata/Uyarı Durumu"]
    assert row["Durum"] == "HATA"


def test_compare_workbooks_without_rules(tmp_path):
    customer, erp, _ = _source_files(tmp_path)
    output = tmp_path / "no_rules.xlsx"
    result = compare_workbooks(customer, erp, output_path=output)

    assert result.total_part_count == 5
    assert output.exists()
    # Comparison without rules should work and not fail with any missing rules error
    cust_row = next(r for r in result.rows if r["Part Number"] == "ONLY-CUSTOMER")
    assert "Sistemde Yok: ERP dosyasında bulunamadı" in cust_row["Hata/Uyarı Durumu"]
    con_row = next(r for r in result.rows if r["Part Number"] == "CON-003")
    assert "Montaj Tipi Çelişkisi" in con_row["Hata/Uyarı Durumu"]


def test_multi_customer_files_aggregated_against_single_erp(tmp_path):
    tr1_file = tmp_path / "TR1.xlsx"
    st1_file = tmp_path / "ST1.xlsx"
    erp_file = tmp_path / "erp.xlsx"

    _write_book(tr1_file, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["AC0603KRX7R9BB104", "100nF 50V", "C10, C14, C45, C47", 4],
        ["CAP-01", "100nF 50V", "C7", 1],
    ])
    _write_book(st1_file, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["AC0603KRX7R9BB104", "100nF 50V", "C18, C22", 2],
        ["CAP-02", "10uF 25V", "C7", 1],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["AC0603KRX7R9BB104", "100nF 50V SMD", "TR1_C10, TR1_C14, TR1_C45, TR1_C47, ST1_C18, ST1_C22", 6, "SMD"],
        ["CAP-01", "100nF 50V SMD", "TR1_C7", 1, "SMD"],
        ["CAP-02", "10uF 25V SMD", "ST1_C7", 1, "SMD"],
    ])

    output = tmp_path / "multi_customer_out.xlsx"
    result = compare_workbooks([tr1_file, st1_file], erp_file, output_path=output)

    assert result.total_part_count == 3
    ac_row = next(r for r in result.rows if r["Part Number"] == "AC0603KRX7R9BB104")
    assert str(ac_row["Müşteri Qty"]) == "6"
    assert str(ac_row["ERP Qty"]) == "6"
    assert "Miktar Uyuşmazlığı" not in ac_row["Hata/Uyarı Durumu"]
    assert "yinelenen Part Number" not in ac_row["Hata/Uyarı Durumu"]
    assert ac_row["Durum"] == "UYGUN"

    cap1 = next(r for r in result.rows if r["Part Number"] == "CAP-01")
    assert cap1["Durum"] == "UYGUN"
    assert str(cap1["Müşteri Qty"]) == "1"

    cap2 = next(r for r in result.rows if r["Part Number"] == "CAP-02")
    assert cap2["Durum"] == "UYGUN"
    assert str(cap2["Müşteri Qty"]) == "1"


def test_multi_sheet_single_customer_workbook_aggregated(tmp_path):
    wb_file = tmp_path / "panel_customer.xlsx"
    erp_file = tmp_path / "erp_panel.xlsx"

    wb = Workbook()
    ws1 = wb.active
    ws1.title = "TR1"
    ws1.append(["Part Number", "Value", "Part", "Qty"])
    ws1.append(["AC0603KRX7R9BB104", "100nF 50V", "C1, C2, C3", 3])

    ws2 = wb.create_sheet("ST1")
    ws2.append(["Part Number", "Value", "Part", "Qty"])
    ws2.append(["AC0603KRX7R9BB104", "100nF 50V", "C4, C5, C6, C7, C8", 5])

    wb.save(wb_file)
    wb.close()

    _write_book(erp_file, "ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["AC0603KRX7R9BB104", "100nF 50V SMD", "TR1_C1, TR1_C2, TR1_C3, ST1_C4, ST1_C5, ST1_C6, ST1_C7, ST1_C8", 8, "SMD"]
    ])

    output = tmp_path / "multi_sheet_out.xlsx"
    result = compare_workbooks(wb_file, erp_file, output_path=output)

    assert result.total_part_count == 1
    row = result.rows[0]
    assert row["Part Number"] == "AC0603KRX7R9BB104"
    assert str(row["Müşteri Qty"]) == "8"
    assert str(row["ERP Qty"]) == "8"
    assert row["Durum"] == "UYGUN"


def test_output_headers_include_source_and_references(tmp_path):
    from bom_enricher.comparison import OUTPUT_HEADERS
    expected_headers = (
        "Durum",
        "Müşteri Part Number",
        "ERP Part Number",
        "Müşteri Qty",
        "ERP Qty",
        "Müşteri Value",
        "ERP Description",
        "Müşteri TH/SMD",
        "ERP TH/SMD",
        "Kaynak Kart / BOM",
        "Müşteri Referans",
        "ERP Referans",
        "Hata/Uyarı Durumu",
    )
    assert OUTPUT_HEADERS == expected_headers

    customer, erp, _ = _source_files(tmp_path)
    output = tmp_path / "test_headers_out.xlsx"
    compare_workbooks(customer, erp, output_path=output)

    wb = load_workbook(output, read_only=True)
    try:
        ws = wb.active
        headers = [cell.value for cell in ws[1]]
        assert headers == list(expected_headers)
    finally:
        wb.close()


def test_multi_bom_source_breakdown_and_references(tmp_path):
    file_a = tmp_path / "BoardA.xlsx"
    file_b = tmp_path / "BoardB.xlsx"
    erp_file = tmp_path / "ERP_Combined.xlsx"

    _write_book(file_a, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RC0603FR-0710KL", "10k 1%", "C1, C2", 2]
    ])
    _write_book(file_b, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RC0603FR-0710KL", "10k 1%", "C3, C4, C5", 3]
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["RC0603FR-0710KL", "10k 1% 0603 SMD", "C1, C2, C3, C4, C5", 5, "S"]
    ])

    result = compare_workbooks([file_a, file_b], erp_file)
    assert len(result.rows) == 1
    row = result.rows[0]

    assert row["Durum"] == "UYGUN"
    assert str(row["Müşteri Qty"]) == "5"
    assert "BoardA.xlsx" in row["Kaynak Kart / BOM"] and "2 adet" in row["Kaynak Kart / BOM"]
    assert "BoardB.xlsx" in row["Kaynak Kart / BOM"] and "3 adet" in row["Kaynak Kart / BOM"]
    # Check that references are populated
    assert "C1" in row["Müşteri Referans"]
    assert "C5" in row["Müşteri Referans"]
    assert "C1" in row["ERP Referans"]


def test_prefix_delimiter_flexibility_and_unmapped_warning(tmp_path):
    tr1_file = tmp_path / "TR1.xlsx"
    unknown_file = tmp_path / "Unknown_Board.xlsx"
    erp_file = tmp_path / "ERP_Delimiters.xlsx"

    _write_book(tr1_file, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["CAP-TR1", "10uF", "C1, C2", 2]
    ])
    _write_book(unknown_file, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RES-UNK", "1k", "R99", 1]
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["CAP-TR1", "10uF SMD", "TR1.C1, TR1.C2", 2, "S"],
        ["RES-UNK", "1k SMD", "ST1_R99, ST1_R100", 2, "S"],
    ])

    result = compare_workbooks([tr1_file, unknown_file], erp_file)

    # TR1.C1 delimiter dot should be recognized as prefix TR1 and match customer TR1.xlsx C1, C2
    tr1_row = next(r for r in result.rows if "CAP-TR1" in r["Part Number"])
    assert tr1_row["Durum"] == "UYGUN"
    assert "TR1_C1" in tr1_row["Müşteri Referans"]
    assert "TR1_C2" in tr1_row["Müşteri Referans"]
    assert "TR1_C1" in tr1_row["ERP Referans"]

    # Unknown_Board.xlsx cannot be mapped to ST1 prefix (neither sheet, file, nor acronym matches)
    unk_row = next(r for r in result.rows if "RES-UNK" in r["Part Number"])
    assert "Önek Eşleşemedi" in unk_row["Hata/Uyarı Durumu"]


def test_ref_diff_details_in_issue_message(tmp_path):
    cust_file = tmp_path / "Cust.xlsx"
    erp_file = tmp_path / "ERP.xlsx"

    _write_book(cust_file, "BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RES-DIFF", "10k", "ST1_R28, ST3_R56", 2]
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["RES-DIFF", "10k SMD", "ST1_R28, ST3_R55", 2, "S"]
    ])

    result = compare_workbooks(cust_file, erp_file)
    row = next(r for r in result.rows if "RES-DIFF" in r["Part Number"])

    issue = row["Hata/Uyarı Durumu"]
    assert "Dizgi/Referans farkı" in issue
    assert "Fark: Müşteride Farklı/Fazla: ST3_R56 | ERP'de Farklı/Fazla: ST3_R55" in issue
    assert "Müşteri: " in issue
    assert "ERP: " in issue


def test_rulebook_manufacturer_registry(tmp_path):
    rules_file = tmp_path / "Rules.xlsx"
    _write_book(rules_file, "BİRLEŞTİRİLMİŞ", [
        "MALZEME TİPİ", "ÖZELLİK (ATTRIBUTE)", "ÖZELLİK AÇIKLAMASI", "VALUE",
        "VALUE AÇIKLAMASI", "LANGU", "SIRALAMA (SORTNO)", "PREFIX", "SUFFIX",
    ], [
        ["CAP", 1, "Mounting", "S", "SMD", "T", 0, "CAP", None],
        ["CAP", 105, "Package", "S3", "0805 Package,", "T", 10, None, None],
        ["CAP", 16, "Value Capacitors", "A1", "10uF,", "T", 20, None, None],
        ["CAP", 10, "Voltage", "C7", "25V,", "T", 30, None, None],
        ["DIO", 7, "Q", "DI", "Diodes", "T", 80, "-", None],
        ["DIO", 7, "Q", "CR", "Cree Inc.", "T", 80, "-", None],
        ["RES", 7, "Q", "QA", "Qualitek Delta,", "T", 80, "-", None],
        ["RES", 7, "Q", "TWS", "Taiwan Semiconductor", "T", 80, "-", None],
        ["CON", 7, "Q", "SL", "Sullins Connector", "T", 80, "-", None],
    ])
    rulebook = load_rulebook(rules_file)
    terms = [item[0] for item in rulebook.manufacturers]

    # Curated aliases from KNOWN_MANUFACTURERS present
    assert "diodes inc" in terms
    assert "diodes incorporated" in terms
    # Bare generic 'diodes' must NOT be in terms
    assert "diodes" not in terms
    # Country 'taiwan' alone must NOT be in terms
    assert "taiwan" not in terms
    assert "taiwan semiconductor" in terms
    # Stripped suffixes
    assert "cree" in terms
    assert "qualitek delta" in terms
    assert "sullins" in terms
    # Sorted descending by length
    lengths = [len(t) for t in terms]
    assert lengths == sorted(lengths, reverse=True)


def test_cross_matching_with_customer_internal_code_in_erp(tmp_path):
    from bom_enricher.comparison import compare_workbooks
    import pandas as pd

    cust_path = tmp_path / "customer_internal.xlsx"
    pd.DataFrame({
        "Parça": [37],
        "DTSIS KODU": ["H010101005006"],
        "ÜRETİCİ KODU": ["MBR0540T1G"],
        "REFERANS": ["D13,D15"],
        "MIKTAR": [2],
        "DEĞER": ["MBR0540"],
    }).to_excel(cust_path, index=False)

    erp_path = tmp_path / "erp_internal.xlsx"
    pd.DataFrame({
        "Part Number": ["H010101005006"],
        "Description": ["MBR0540 SMD DIYOT"],
        "Reference": ["D13,D15"],
        "Qty": [2],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 1
    row = res.rows[0]
    assert row["Durum"] == "UYGUN"
    assert "H010101005006" in row["Müşteri Part Number"]
    assert "MBR0540T1G" in row["Müşteri Part Number"]
    assert row["ERP Part Number"] == "H010101005006"


def test_cross_matching_with_manufacturer_code_in_erp(tmp_path):
    from bom_enricher.comparison import compare_workbooks
    import pandas as pd

    cust_path = tmp_path / "customer_mfr.xlsx"
    pd.DataFrame({
        "Parça": [37],
        "DTSIS KODU": ["H010101005006"],
        "ÜRETİCİ KODU": ["MBR0540T1G"],
        "REFERANS": ["D13,D15"],
        "MIKTAR": [2],
        "DEĞER": ["MBR0540"],
    }).to_excel(cust_path, index=False)

    erp_path = tmp_path / "erp_mfr.xlsx"
    pd.DataFrame({
        "Part Number": ["MBR0540T1G"],
        "Description": ["MBR0540 SMD DIYOT"],
        "Reference": ["D13,D15"],
        "Qty": [2],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 1
    row = res.rows[0]
    assert row["Durum"] == "UYGUN"
    assert "MBR0540T1G" in row["Müşteri Part Number"]
    assert row["ERP Part Number"] == "MBR0540T1G"


def test_generic_non_hardcoded_company_code_matching(tmp_path):
    from bom_enricher.comparison import compare_workbooks
    import pandas as pd

    cust_path = tmp_path / "customer_generic.xlsx"
    pd.DataFrame({
        "Parça": [1],
        "VESTEL KODU": ["V-998877"],
        "MANUFACTURER PART NUMBER": ["STM32F407VGT6"],
        "REFERANS": ["U1"],
        "MIKTAR": [1],
        "DEĞER": ["STM32F407"],
    }).to_excel(cust_path, index=False)

    erp_path = tmp_path / "erp_generic.xlsx"
    pd.DataFrame({
        "Part Number": ["V-998877"],
        "Description": ["STM32 MCU LQFP100"],
        "Reference": ["U1"],
        "Qty": [1],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 1
    row = res.rows[0]
    assert row["Durum"] == "UYGUN"
    assert "V-998877" in row["Müşteri Part Number"]
    assert "STM32F407VGT6" in row["Müşteri Part Number"]


def test_real_user_dtsis_bom_comparison_snippet(tmp_path):
    import io
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    csv_data = """Parça,FULL,MIKTAR,DTSIS KODU,ÜRETİCİ KODU,REFERANS,DEĞER,KILIF,MontajTipi,Revised: 03.09.2026
37,+,2,H010101005006,MBR0540T1G,"D13,D15",MBR0540,smdmbr0540,SMD,
44,+,8,H010101005052,SD12CT1G,"D29,D30,D34,D35,D41,D43,D44,D46",SD12CT1G,SOD-323_SD12CT,SMD,
"""
    df_cust = pd.read_csv(io.StringIO(csv_data))
    cust_path = tmp_path / "user_cust.xlsx"
    df_cust.to_excel(cust_path, index=False)

    # In ERP, the Part Numbers are the customer's DTSIS codes!
    df_erp = pd.DataFrame({
        "Part Number": ["H010101005006", "H010101005052"],
        "Description": ["MBR0540", "SD12CT1G"],
        "Reference": ["D13,D15", "D29,D30,D34,D35,D41,D43,D44,D46"],
        "Qty": [2, 8],
    })
    erp_path = tmp_path / "user_erp.xlsx"
    df_erp.to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 2
    assert all(r["Durum"] == "UYGUN" for r in res.rows)
    assert res.rows[0]["ERP Part Number"] == "H010101005006"
    assert "H010101005006" in res.rows[0]["Müşteri Part Number"]
    assert "MBR0540T1G" in res.rows[0]["Müşteri Part Number"]


def test_dnp_and_unpopulated_items_flagged_as_warning_not_error(tmp_path):
    """Items explicitly marked DNP/NP or without codes should be classified as UYARI when missing from ERP."""
    import io
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_csv = """Parça,FULL,MIKTAR,DTSIS KODU,ÜRETİCİ KODU,REFERANS,DEĞER,KILIF,MontajTipi
1,+,2,H010101005006,MBR0540T1G,"D13,D15",MBR0540,smdmbr0540,SMD
2,DNP,1,,,ANT1,JCA201 GPS ANTENNA,DUMMY,MECH
3,DNP,3,,,"C3,C15,C20",DNP,SMC0603,SMD
4,NP,2,,,"C178,C181",2u2/50V,SMC1206,SMD
5,+,8,,,FL_STD1,FIDUCIAL,fl_std2,SMD
6,+,1,,,DISPLAY1,RB070D50N15B,DUMMY,MECH
7,+,1,REAL_CODE,REAL_MPN,U99,REAL_IC,SOIC8,SMD
"""
    cust_path = tmp_path / "cust_dnp.xlsx"
    pd.read_csv(io.StringIO(cust_csv)).to_excel(cust_path, index=False)

    erp_csv = """No,Part,Qty,Value,Part Number,Manufacturer
1,"D13, D15",2.0,"SMD SOD-123 Schottky",H010101005006,Onsemi
"""
    erp_path = tmp_path / "erp_dnp.xlsx"
    pd.read_csv(io.StringIO(erp_csv)).to_excel(erp_path, index=False)

    output_path = tmp_path / "report_dnp.xlsx"
    res = compare_workbooks(cust_path, erp_path, output_path=output_path)
    find_row = lambda ref: next(r for r in res.rows if ref in r["Müşteri Referans"])

    # 1. Real matched item
    row_d13 = find_row("D13")
    assert row_d13["Durum"] == "UYGUN"

    # 2. DNP items should be UYARI (warning), not HATA (error)
    row_ant1 = find_row("ANT1")
    assert row_ant1["Durum"] == "UYARI"
    assert "Montaj Dışı / ERP'ye Girilmez" in row_ant1["Hata/Uyarı Durumu"]

    row_c3 = find_row("C3")
    assert row_c3["Durum"] == "UYARI"
    assert "Montaj Dışı / ERP'ye Girilmez" in row_c3["Hata/Uyarı Durumu"]

    # 3. NP item should be UYARI
    row_c178 = find_row("C178")
    assert row_c178["Durum"] == "UYARI"
    assert "Montaj Dışı / ERP'ye Girilmez" in row_c178["Hata/Uyarı Durumu"]

    # 4. Fiducial optical mark should be UYARI
    row_fl = find_row("FL_STD1")
    assert row_fl["Durum"] == "UYARI"
    assert "Fiducial" in row_fl["Hata/Uyarı Durumu"]

    # 5. Dummy mechanical display should be UYARI
    row_disp = find_row("DISPLAY1")
    assert row_disp["Durum"] == "UYARI"
    assert "Mekanik" in row_disp["Hata/Uyarı Durumu"]

    # 6. Real assembly component with code that is missing in ERP MUST remain HATA!
    row_u99 = find_row("U99")
    assert row_u99["Durum"] == "HATA"
    assert "Sistemde Yok: ERP dosyasında bulunamadı" in row_u99["Hata/Uyarı Durumu"]

    # 7. Verify Excel report coloring (light blue for non-assembly, red for errors)
    from openpyxl import load_workbook
    wb = load_workbook(output_path)
    sheet = wb.active
    # Find row with ANT1 and row with U99 in Excel
    ant1_fill = None
    u99_fill = None
    for r in sheet.iter_rows(min_row=2):
        row_vals = [str(c.value or '') for c in r]
        if any("ANT1" in v for v in row_vals):
            ant1_fill = r[0].fill.fgColor.rgb
        if any("U99" in v for v in row_vals):
            u99_fill = r[0].fill.fgColor.rgb

    assert ant1_fill == "00D9E1F2" or ant1_fill == "D9E1F2"  # Light blue
    assert u99_fill == "00FCE8E6" or u99_fill == "FCE8E6"    # Light red


def test_varied_cad_bom_comparison(tmp_path):
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    # Customer BOM in Altium format with Comment, Description, Footprint, LibRef, and range designator
    cust_path = tmp_path / "altium_customer.xlsx"
    pd.DataFrame({
        "Comment": ["10k", "100nF"],
        "Description": ["RES 10K 1% 0603", "CAP CER 100NF 50V 0603"],
        "Designator": ["R1-R3", "C1, C2"],
        "Footprint": ["0603", "0603"],
        "LibRef": ["RC0603FR-0710KL", "CC0603KRX7R9BB104"],
        "Quantity": [3, 2],
    }).to_excel(cust_path, index=False)

    # ERP BOM with standard columns
    erp_path = tmp_path / "erp_cad.xlsx"
    pd.DataFrame({
        "Part Number": ["RC0603FR-0710KL", "CC0603KRX7R9BB104"],
        "Description": ["RES 10K 0603 SMD", "CAP 100NF 0603 SMD"],
        "Reference": ["R1, R2, R3", "C1, C2"],
        "Qty": [3, 2],
        "Mounting": ["SMD", "SMD"],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 2
    assert all(r["Durum"] == "UYGUN" for r in res.rows)
    r1 = next(r for r in res.rows if r["ERP Part Number"] == "RC0603FR-0710KL")
    assert str(r1["Müşteri Qty"]) == "3"
    assert "10k" in r1["Müşteri Value"]
    assert "RES 10K 1% 0603" in r1["Müşteri Value"]


def test_comparison_lr_symmetry_reconciliation(tmp_path):
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_path = tmp_path / "cust_lr.xlsx"
    pd.DataFrame({
        "Designator": ["ST1L_B1, ST1L_B2, ST1R_B1, ST1R_B2"],
        "Part Number": ["ZTL432AQFTA"],
        "Quantity": [2],  # per-lamp count
        "Description": ["Voltage Reference SOT23"],
    }).to_excel(cust_path, index=False)

    erp_path = tmp_path / "erp_lr.xlsx"
    pd.DataFrame({
        "Part Number": ["ZTL432AQFTA"],
        "Description": ["Voltage Reference SOT23"],
        "Reference": ["ST1L_B1, ST1L_B2, ST1R_B1, ST1R_B2"],
        "Qty": [4],  # total vehicle count
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 1
    assert res.rows[0]["Durum"] == "UYGUN"
    assert str(res.rows[0]["ERP Qty"]) == "4"


def test_comparison_satellite_board_lr_expansion(tmp_path):
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_path = tmp_path / "cust_multi.xlsx"
    with pd.ExcelWriter(cust_path) as writer:
        pd.DataFrame({
            "Designator": ["C1, C2"],
            "Part Number": ["AC0603KPX7R9BB102"],
            "Quantity": [2],
            "Description": ["CAP 1nF 50V 0603"],
        }).to_excel(writer, sheet_name="STOP TAIL 2 PCB", index=False)

    erp_path = tmp_path / "erp_multi.xlsx"
    pd.DataFrame({
        "Part Number": ["AC0603KPX7R9BB102"],
        "Description": ["CAP 1nF 50V 0603"],
        "Reference": ["ST2L_C1, ST2L_C2, ST2R_C1, ST2R_C2"],
        "Qty": [4],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    assert len(res.rows) == 1
    assert res.rows[0]["Durum"] == "UYGUN"
    assert str(res.rows[0]["ERP Qty"]) == "4"


def test_comparison_active_and_nm_reconciliation(tmp_path):
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_path = tmp_path / "cust_nm.xlsx"
    pd.DataFrame({
        "Designator": ["R1, R2", "R3, R4"],
        "Part Number": ["AC0603FR-0710KL", "AC0603FR-0710KL"],
        "Quantity": [2, 2],
        "Description": ["RES 10k 0603", "RES 10k 0603"],
        "Process": ["SMD", "NM"],
    }).to_excel(cust_path, index=False)

    erp_path = tmp_path / "erp_nm.xlsx"
    pd.DataFrame({
        "Part Number": ["4E12000022(AC0603FR-0710KL)"],
        "Description": ["RES 10k 0603"],
        "Reference": ["R1, R2, R3, R4"],
        "Qty": [4],
    }).to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    durums = [r["Durum"] for r in res.rows]
    assert "UYGUN" in durums
    assert "UYARI" in durums
    assert "HATA" not in durums


def test_issue_explanations_are_detailed_and_clean_for_uygun(tmp_path):
    """Verify that UYGUN rows have clean issue strings, while UYARI and HATA rows have descriptive explanations."""
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_df = pd.DataFrame({
        "Part Number": [
            "AC0603KPX7R9BB102",
            "CR1220",
            "MISSING_IC_123",
            "MURATA_CAP_47N",
        ],
        "Description": [
            "CAP 1nF 50V 0603",
            "3V Lithium Coin Cell Battery",
            "Power Management IC",
            "CAP 4.7nF 50V 0603",
        ],
        "Reference": [
            "C1, C2",
            "BATT1",
            "U1",
            "C10, C11",
        ],
        "Quantity": [2, 1, 1, 2],
    })
    cust_path = tmp_path / "cust_explain.xlsx"
    cust_df.to_excel(cust_path, index=False)

    erp_df = pd.DataFrame({
        "Part Number": [
            "AC0603KPX7R9BB102",
            "MURATA_CAP_47U",
        ],
        "Description": [
            "CAP 1nF 50V 0603",
            "CAP 4.7uF 100V 1210",
        ],
        "Reference": [
            "C1, C2",
            "C10, C11",
        ],
        "Qty": [2, 2],
    })
    erp_path = tmp_path / "erp_explain.xlsx"
    erp_df.to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    ref_col = next(k for k in res.rows[0] if "Referans" in k and "ERP" not in k)
    durum_col = next(k for k in res.rows[0] if k.startswith("Durum"))
    hata_col = next(k for k in res.rows[0] if "Hata" in k)
    find_row = lambda ref: next(r for r in res.rows if ref in r[ref_col])

    # 1. UYGUN row must have clean / empty issue column
    c1_row = find_row("C1")
    assert c1_row[durum_col] == "UYGUN"
    assert c1_row[hata_col] == ""

    # 2. Battery / Mechanical accessory must be UYARI with box-build explanation
    batt_row = find_row("BATT1")
    assert batt_row[durum_col] == "UYARI"
    assert "Kutu Montajı" in batt_row[hata_col] or "Mekanik" in batt_row[hata_col]

    # 3. Missing item in ERP must be HATA with clear "ERP'de Eksik Kalem" explanation
    u1_row = find_row("U1")
    assert u1_row[durum_col] == "HATA"
    assert "ERP'de Eksik Kalem (Sistemde Yok" in u1_row[hata_col]

    # 4. Critical value mismatch must explain the difference
    c10_row = find_row("C10")
    assert c10_row[durum_col] == "HATA"
    assert "Kritik Değer" in c10_row[hata_col] or "Kapasite" in c10_row[hata_col]


def test_delta_v_orta_altium_bom_comparison(tmp_path):
    """Verify Delta-V Orta Altium BOM with # codes, quantity discrepancies, and bare PCB."""
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_rows = [
        ["", "", "", "", "", "", ""],
        ["", "Bill of Materials (BOM)", "", "", "", "", ""],
        ["", "PCB Design", "DV_GDM_ORTA_V2.PrjPcb", "", "", "", ""],
        ["", "Project", "DV_GDM_ORTA_V2.PrjPcb", "", "Variant", "DV_GDM_ORTA_V2", ""],
        ["", "", "", "", "", "", ""],
        ["#", "Manufacturer Part Number", "Description", "", "Quantity", "Designator", "Mounting Type"],
        [1, "LT3092ITS8#TRPBF", "Current Source Regulator 200mA TSOT-23-8", "", 2, "U2, U5", "Surface Mount"],
        [2, "LTST-C230KRKT", "Red 631nm LED Indication 1206", "", 2, "L1, L2", "Surface Mount"],
        [3, "RC0603FR-072K2L", "2.2 kOhms Chip Resistor 0603", "", 3, "R4, R25, R48, R13, R17, R36, R39", "Surface Mount"],
    ]
    cust_df = pd.DataFrame(cust_rows)
    cust_path = tmp_path / "cust_orta.xlsx"
    cust_df.to_excel(cust_path, index=False, header=False)

    erp_df = pd.DataFrame({
        "No": [1, 2, 3, 4],
        "Part": ["U2, U5", "L1, L2", "R4, R25, R48, R13, R17, R36, R39", "PCB"],
        "Qty": [2.0, 1.0, 7.0, 1.0],
        "Value": ["TSOT-23-8 Regulator", "Red 1206 LED", "2k2 SMD", "FR4 PCB"],
        "Part Number": ["LT3092ITS8#TRPBF", "LTST-C230KRKT", "RC0603FR-072K2L", "DV_GDM_ORTA_V2_PCB"],
        "Manufacturer": ["Analog Devices", "Liteon", "Yageo", "YOK"],
    })
    erp_path = tmp_path / "erp_orta.xlsx"
    erp_df.to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    ref_col = next(k for k in res.rows[0] if "Referans" in k and "ERP" not in k)
    find_row = lambda ref: next(r for r in res.rows if ref in r[ref_col] or ref in r["ERP Referans"])

    # 1. Component with # in MPN should match cleanly as UYGUN
    u2_row = find_row("U2")
    assert u2_row["Durum"] == "UYGUN"
    assert u2_row["Hata/Uyarı Durumu"] == ""

    # 2. LED has Qty 2 vs 1 (ERP has internal qty-ref mismatch: qty 1, 2 refs)
    l1_row = find_row("L1")
    assert l1_row["Durum"] == "HATA"
    assert "Miktar Uyuşmazlığı" in l1_row["Hata/Uyarı Durumu"]

    # 3. Resistor has customer internal qty-ref mismatch (qty 3, 7 refs)
    r4_row = find_row("R4")
    assert r4_row["Durum"] == "HATA"
    assert "Müşteri Qty ile Referans sayısı uyumsuz" in r4_row["Hata/Uyarı Durumu"]

    # 4. Bare PCB should be UYARI
    pcb_row = find_row("PCB")
    assert pcb_row["Durum"] == "UYARI"
    assert "Ham PCB" in pcb_row["Hata/Uyarı Durumu"]



def test_split_multi_code_preserves_special_characters_and_packaging_variants():
    from bom_enricher.comparison import _split_multi_code

    # Space separated codes
    res1 = _split_multi_code("ADR4525WBRZ-R7 ADR4525ARZ")
    assert "ADR4525WBRZ-R7" in res1
    assert "ADR4525ARZ" in res1

    # Company code and MPN in parens
    res2 = _split_multi_code("H010101005006 (MBR0540T1G)")
    assert "H010101005006" in res2
    assert "MBR0540T1G" in res2

    # Packaging code with comma
    res3 = _split_multi_code("PESD5V0S5UD,115")
    assert "PESD5V0S5UD,115" in res3
    assert "PESD5V0S5UD" in res3

    # Linear Tech / ADI #TRPBF packaging code
    res4 = _split_multi_code("LT3092ITS8#TRPBF")
    assert "LT3092ITS8#TRPBF" in res4
    assert "LT3092ITS8" in res4

    # Packaging variant with attached parens and comma
    res5 = _split_multi_code("TLP293(BL-TPL,E)")
    assert "TLP293(BL-TPL,E)" in res5
    assert "TLP293" in res5

    # Slash variant packaging inside parens
    res6 = _split_multi_code("CL10B104KB8NNN(C/D)")
    assert "CL10B104KB8NNN(C/D)" in res6
    assert "CL10B104KB8NNNC" in res6
    assert "CL10B104KB8NNND" in res6


def test_erp_table_profiling(tmp_path):
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks, load_records

    # 1. ERP file with 'Parça' as sequential integers 1..N, 'REFERANS' as designators,
    # and both 'DTSİS KODU' and 'ÜRETİCİ KODU'
    erp_df = pd.DataFrame({
        "Parça": [1, 2],
        "DTSİS KODU": ["H010101005006", "H020202008001"],
        "ÜRETİCİ KODU": ["MBR0540T1G", "STM32F103C8T6"],
        "TANIM": ["SCHOTTKY DIODE SOD123", "MCU LQFP48 72MHz"],
        "REFERANS": ["D13, D15", "U1"],
        "ADET": [2, 1],
    })
    erp_path = tmp_path / "erp_profile.xlsx"
    erp_df.to_excel(erp_path, index=False)

    erp_records = load_records(erp_path, kind="erp")
    assert len(erp_records) == 2

    # Verify 'REFERANS' was mapped to reference, NOT 'Parça' (integers 1..N)
    assert erp_records[0].reference == "D13, D15"
    assert erp_records[0].reference != "1"
    assert erp_records[1].reference == "U1"

    # Verify both 'DTSİS KODU' and 'ÜRETİCİ KODU' captured in all_codes
    assert "H010101005006" in erp_records[0].all_codes
    assert "MBR0540T1G" in erp_records[0].all_codes
    assert "H020202008001" in erp_records[1].all_codes
    assert "STM32F103C8T6" in erp_records[1].all_codes

    # 2. Customer row with bare number '1' as designator generates malformed designator warning
    cust_df = pd.DataFrame({
        "Designator": ["D13, D15", "1"],
        "Part Number": ["MBR0540T1G", "STM32F103C8T6"],
        "Description": ["SCHOTTKY DIODE SOD123", "MCU LQFP48 72MHz"],
        "Qty": [2, 1],
    })
    cust_path = tmp_path / "cust_profile.xlsx"
    cust_df.to_excel(cust_path, index=False)

    res = compare_workbooks(cust_path, erp_path)
    # Find STM32 row
    stm_row = next(r for r in res.rows if "STM32F103C8T6" in r.get("Part Number", "") or "STM32F103C8T6" in r.get("ERP Part Number", ""))
    issue_text = stm_row["Hata/Uyarı Durumu"]
    assert "Malformed reference designator" in issue_text or "missing component class letter" in issue_text


def test_multi_row_annotation(tmp_path):
    from openpyxl import Workbook
    from bom_enricher.comparison import compare_workbooks

    wb = Workbook()
    ws = wb.active
    ws.title = "BOM"
    ws.append(["Part Number", "Description", "Designator", "Quantity"])  # Row 1
    ws.append(["BLM21PG221SN1D", "Ferrite Bead 0805", "L1, L2, L3, L4, L5, L6, L7, L8, L9, L10, L11, L12", 12])  # Row 2
    for i in range(3, 18):
        ws.append([f"RES-{i:03d}", f"{i}k Resistor", f"R{i}", 1])
    ws.append(["BLM21PG221SN1D", "Ferrite Bead 0805", "L13, L14", 2])  # Row 18
    for i in range(19, 21):
        ws.append([f"CAP-{i:03d}", f"{i}uF Capacitor", f"C{i}", 1])
    ws.append(["IND-001", "Choke Inductor", "L2, L3, L4, L5, L6, L8, L9", 6])  # Row 21
    cust_path = tmp_path / "customer_bom.xlsx"
    wb.save(cust_path)
    wb.close()

    wb_erp = Workbook()
    ws_erp = wb_erp.active
    ws_erp.title = "ERP"
    ws_erp.append(["Part Number", "Description", "Designator", "Quantity", "TH/SMD"])
    ws_erp.append(["BLM21PG221SN1D", "Ferrite Bead 0805 SMD", "L1, L2, L3, L4, L5, L6, L7, L8, L9, L10, L11, L12, L13, L14", 14, "SMD"])
    ws_erp.append(["IND-001", "Choke Inductor SMD", "L2, L3, L4, L5, L6, L8, L9", 6, "SMD"])
    for i in range(3, 18):
        ws_erp.append([f"RES-{i:03d}", f"{i}k Resistor SMD", f"R{i}", 1, "SMD"])
    for i in range(19, 21):
        ws_erp.append([f"CAP-{i:03d}", f"{i}uF Capacitor SMD", f"C{i}", 1, "SMD"])
    erp_path = tmp_path / "erp_bom.xlsx"
    wb_erp.save(erp_path)
    wb_erp.close()

    res = compare_workbooks(cust_path, erp_path)

    blm_row = next(r for r in res.rows if r.get("Part Number") == "BLM21PG221SN1D")
    assert blm_row["Kaynak Kart / BOM"] == "Satır 2 (12 adet) + Satır 18 (2 adet)"
    assert blm_row["Müşteri Qty"] == "14"
    assert blm_row["Durum"] == "UYGUN"

    ind_row = next(r for r in res.rows if r.get("Part Number") == "IND-001")
    assert "Satır 21: Müşteri Qty ile Referans sayısı uyumsuz (Qty: 6, Ref: 7)" in ind_row["Hata/Uyarı Durumu"]
    assert ind_row["Durum"] == "HATA"


def test_cross_component_refdes_reconciliation_and_near_miss(tmp_path):
    """Verify cross-component reference reconciliation and near-miss designator typo detection.

    When an ERP item merges two different customer components (e.g. Amber LED + Yellow LED),
    the excess references in the merged row should be linked to the missing customer row,
    pinpointing exact designator typos like T2R_LED1 (Customer) vs T2R_LED2 (ERP).
    """
    import pandas as pd
    from bom_enricher.comparison import compare_workbooks

    cust_df = pd.DataFrame({
        "Part Number": ["LA_G6SP_AMBER", "LY_G6SP_YELLOW"],
        "Description": ["Amber LED 1206", "Yellow LED 1206"],
        "Reference": [
            "ST1L_LED1, ST1L_LED2, ST1R_LED1, ST1R_LED2",
            "T1L_LED1, T1R_LED1, T2L_LED1, T2R_LED1",
        ],
        "Quantity": [4, 4],
    })
    cust_path = tmp_path / "cust_cross.xlsx"
    cust_df.to_excel(cust_path, index=False)

    erp_df = pd.DataFrame({
        "Part Number": ["LA_G6SP_AMBER"],
        "Description": ["Amber LED 1206 SMD"],
        "Reference": ["ST1L_LED1, ST1L_LED2, ST1R_LED1, ST1R_LED2, T1L_LED1, T1R_LED1, T2L_LED1, T2R_LED2"],
        "Qty": [8],
        "Mounting": ["SMD"],
    })
    erp_path = tmp_path / "erp_cross.xlsx"
    erp_df.to_excel(erp_path, index=False)

    res = compare_workbooks(cust_path, erp_path)

    amber_row = next(r for r in res.rows if r.get("Part Number") == "LA_G6SP_AMBER")
    yellow_row = next(r for r in res.rows if r.get("Part Number") == "LY_G6SP_YELLOW")

    # 1. Amber row should flag excess refs and pinpoint they belong to LY_G6SP_YELLOW
    assert "LY_G6SP_YELLOW" in amber_row["Hata/Uyarı Durumu"]
    assert "T2R_LED1" in amber_row["Hata/Uyarı Durumu"] and "T2R_LED2" in amber_row["Hata/Uyarı Durumu"]

    # 2. Yellow row should note that its references were placed under LA_G6SP_AMBER with the typo pinpointed
    assert "LA_G6SP_AMBER" in yellow_row["Hata/Uyarı Durumu"]
    assert "T2R_LED1" in yellow_row["Hata/Uyarı Durumu"] and "T2R_LED2" in yellow_row["Hata/Uyarı Durumu"]


def test_range_designators_with_board_prefix_and_spaces(tmp_path):
    cust_file = tmp_path / "TR1_BOM.xlsx"
    erp_file = tmp_path / "ERP.xlsx"
    _write_book(cust_file, "TR1", ["Part Number", "Value", "RefDes", "Qty"], [
        ["MPN-RES1", "10k", "R1 - R5", 5],
        ["MPN-CAP1", "100nF", "C10..C12", 3],
        ["MPN-LED1", "Red LED", "LED1~LED3", 3],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["MPN-RES1", "10k SMD", "TR1_R1, TR1_R2, TR1_R3, TR1_R4, TR1_R5", 5, "SMD"],
        ["MPN-CAP1", "100nF SMD", "TR1_C10, TR1_C11, TR1_C12", 3, "SMD"],
        ["MPN-LED1", "Red LED SMD", "TR1_LED1, TR1_LED2, TR1_LED3", 3, "SMD"],
    ])
    res = compare_workbooks(cust_file, erp_file)
    for row in res.rows:
        assert row["Durum"] == "UYGUN", f"Unexpected issue on {row['Part Number']}: {row['Hata/Uyarı Durumu']}"
        assert row["Hata/Uyarı Durumu"] == ""


def test_multi_underscore_prefix_base_extraction_and_material_inference():
    from bom_enricher.comparison import _ref_base_component, _infer_material_type, PartRecord
    assert _ref_base_component("FOG_L_D1") == ("FOG_L", "D1", "D")
    assert _ref_base_component("ST_LH_R12") == ("ST_LH", "R12", "R")
    rec_cap = PartRecord(part_number="X", description="100nF", mounting="SMD", reference="REV1_C10", material_type="", qty="1")
    rec_res = PartRecord(part_number="Y", description="10K", mounting="SMD", reference="DRL1_R5", material_type="", qty="1")
    assert _infer_material_type(rec_cap, None) == "cap"
    assert _infer_material_type(rec_res, None) == "res"


def test_comma_decimal_and_unit_quantities_and_fractional_preservation(tmp_path):
    cust_file = tmp_path / "cust_qty.xlsx"
    erp_file = tmp_path / "erp_qty.xlsx"
    _write_book(cust_file, "BOM", ["Part Number", "Value", "RefDes", "Qty"], [
        ["MPN-1", "10k", "R1, R2, R3, R4", "4,0 ADET"],
        ["MPN-TAPE", "Kapton Tape", "TAPE1", "0,25"],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["MPN-1", "10k SMD", "R1, R2, R3, R4", "4 PCS", "SMD"],
        ["MPN-TAPE", "Kapton Tape", "TAPE1", "0.25", "SMD"],
    ])
    res = compare_workbooks(cust_file, erp_file)
    for r in res.rows:
        assert r["Durum"] == "UYGUN", f"Row {r['Part Number']} failed: {r['Hata/Uyarı Durumu']}"


def test_dnp_row_with_valid_mpn_not_merged_into_active_or_flagged_as_error(tmp_path):
    cust_file = tmp_path / "cust_dnp.xlsx"
    erp_file = tmp_path / "erp_dnp.xlsx"
    _write_book(cust_file, "BOM", ["Part Number", "Value", "RefDes", "Qty"], [
        ["RC0402FR-0710KL", "10K 0402", "R1, R2", 2],
        ["RC0402FR-0710KL", "10K 0402 (DNP)", "R3 (DNP)", 1],
        ["CL05B104KO5NNNC", "100nF (NOT MOUNTED)", "C99", 1],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["RC0402FR-0710KL", "10K 0402 SMD", "R1, R2", 2, "SMD"],
    ])
    res = compare_workbooks(cust_file, erp_file)
    active_row = next(r for r in res.rows if r["ERP Part Number"] == "RC0402FR-0710KL")
    assert active_row["Durum"] == "UYGUN"
    assert active_row["Hata/Uyarı Durumu"] == ""
    dnp_rows = [r for r in res.rows if r["ERP Part Number"] == ""]
    assert all(r["Durum"] == "UYARI" and "Montaj Dışı" in r["Hata/Uyarı Durumu"] for r in dnp_rows)


def test_multi_sheet_ignores_cover_page_with_project_code_and_keeps_cabin_pcb(tmp_path):
    from openpyxl import Workbook
    from bom_enricher.excel_io import find_customer_bom_sheets
    wb_path = tmp_path / "multi.xlsx"
    wb = Workbook()
    ws_cover = wb.active
    ws_cover.title = "Genel Bilgi"
    ws_cover.append(["Proje Kodu", "PRJ-2026-01"])
    ws_cover.append(["Revizyon", "1.0"])
    ws_bom = wb.create_sheet("CABIN_PCB")
    ws_bom.append(["Part Number", "Description", "Designator", "Quantity"])
    ws_bom.append(["RC0402FR-0710KL", "10K", "R1", 1])
    ws_data = wb.create_sheet("DATA_PCB")
    ws_data.append(["Part Number", "Description", "Designator", "Quantity"])
    ws_data.append(["RC0402FR-07100RL", "100R", "R2", 1])
    ws_spec = wb.create_sheet("PCB Specification File")
    ws_spec.append(["Board Thickness", "1.6mm"])
    wb.save(wb_path)
    wb.close()
    assert find_customer_bom_sheets(wb_path) == ["CABIN_PCB", "DATA_PCB"]


def test_led_and_sw_refdes_pairing_and_inverse_erp_row_split(tmp_path):
    cust_file = tmp_path / "cust_split.xlsx"
    erp_file = tmp_path / "erp_split.xlsx"
    _write_book(cust_file, "BOM", ["Part Number", "Value", "RefDes", "Qty"], [
        ["LA-G6SP / LS-G6SP", "Amber LED", "LED1, LED2, LED3, LED4", 4],
        ["CAP-100N-A", "100nF 50V 0402", "C1, C2, C3, C4", 4],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["LS-G6SP", "Amber LED SMD", "LED1, LED2, LED3, LED4", 4, "SMD"],
        ["CAP-100N-A", "100nF 50V 0402 SMD", "C1, C2", 2, "SMD"],
        ["CAP-100N-B", "100nF 50V 0402 SMD", "C3, C4", 2, "SMD"],
    ])
    res = compare_workbooks(cust_file, erp_file)
    led_row = next(r for r in res.rows if "LS-G6SP" in r["ERP Part Number"])
    assert led_row["Durum"] == "UYGUN"
    assert led_row["Hata/Uyarı Durumu"] == ""
    cap_row = next(r for r in res.rows if "CAP-100N" in r["Part Number"])
    assert cap_row["Durum"] in ("UYGUN", "UYARI")
    assert "Miktar Uyuşmazlığı" not in cap_row["Hata/Uyarı Durumu"]


def test_clean_part_number_preserves_short_non_mpn_parentheticals():
    from bom_enricher.excel_io import clean_part_number
    assert clean_part_number("FUSE (5A)") == "FUSE"
    assert clean_part_number("HEADER (2X5)") == "HEADER"
    # Genuine embedded MPN should be extracted
    assert clean_part_number("DELTA-V (IXTT140P10T)") == "IXTT140P10T"


def test_should_pair_refs_multi_letter_designators():
    from bom_enricher.comparison import _should_pair_refs
    assert _should_pair_refs({"LED1", "LED2"}, {"LED1", "LED2", "LED3"}) is True
    assert _should_pair_refs({"SW1"}, {"SW1", "SW2"}) is True
    assert _should_pair_refs({"FB1", "FB2"}, {"FB1"}) is True


def test_find_ref_near_misses_single_ref_strict_index_diff():
    from bom_enricher.comparison import _find_ref_near_misses
    # Index difference <= 2 and matching board prefix
    nm1 = _find_ref_near_misses({"LED1"}, {"LED2"})
    assert len(nm1) == 1
    # Index difference > 2 should NOT match
    nm2 = _find_ref_near_misses({"LED1"}, {"LED10"})
    assert len(nm2) == 0
    # Different board prefix should NOT match for single-ref
    nm3 = _find_ref_near_misses({"LED1"}, {"T2R_LED1"})
    assert len(nm3) == 0


def test_multi_file_generic_ebom_sheets_auto_resolve_lr_pairs_by_content_without_name_hints(tmp_path):
    """4 opaque files all with sheet 'E-BOM' and NO project metadata must auto-map to ST1/ST2/T1/T2 L+R pairs."""
    f_st1 = tmp_path / "bom_a.xlsx"
    f_t1 = tmp_path / "bom_b.xlsx"
    f_st2 = tmp_path / "bom_c.xlsx"
    f_t2 = tmp_path / "bom_d.xlsx"
    erp_file = tmp_path / "BOMT01.xlsx"

    _write_book(f_st1, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["GCJ31CR71H225KA12L", "CAP 2.2uF 50V 1206", 4, "C1, C2, C5, C6"],
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 2, "C32, C33"],
        ["ACX114YUQ-13R", "TRAN SOT-363", 1, "Q7"],
    ])
    _write_book(f_t1, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["GCJ31CR71H225KA12L", "CAP 2.2uF 50V 1206", 2, "C1, C2"],
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 2, "C14, C15"],
        ["AC0603FR-07130KL", "RES 130K 0603", 1, "R26"],
    ])
    _write_book(f_st2, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 2, "C1, C2"],
        ["LA.G6SP.02", "Amber LED", 2, "LED1, LED2"],
    ])
    _write_book(f_t2, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 1, "C1"],
        ["LY.G6SP.02", "Yellow LED", 1, "LED1"],
    ])
    _write_book(erp_file, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 8, "ST1L_B1, ST1R_B1, ST1L_B2, ST1R_B2, T1L_B1, T1R_B1, T1L_B2, T1R_B2"],
        ["GCJ31CR71H225KA12L", "CAP 2.2uF 50V 1206", 12, "ST1L_C1, ST1R_C1, ST1L_C2, ST1R_C2, ST1L_C5, ST1R_C5, ST1L_C6, ST1R_C6, T1L_C1, T1R_C1, T1L_C2, T1R_C2"],
        # Genuine ERP typo on ST2: only ST2L_C1 and ST2R_C2 instead of C1+C2 on both sides (12 instead of 14)
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 12, "ST1L_C32, ST1R_C32, ST1L_C33, ST1R_C33, ST2L_C1, ST2R_C2, T1L_C14, T1R_C14, T1L_C15, T1R_C15, T2L_C1, T2R_C1"],
        ["ACX114YUQ-13R", "TRAN SOT-363", 2, "ST1L_Q7, ST1R_Q7"],
        ["AC0603FR-07130KL", "RES 130K 0603", 2, "T1L_R26, T1R_R26"],
        ["LA.G6SP.02", "Amber LED", 4, "ST2L_LED1, ST2R_LED1, ST2L_LED2, ST2R_LED2"],
        ["LY.G6SP.02", "Yellow LED", 2, "T2L_LED1, T2R_LED1"],
    ])

    res = compare_workbooks([f_st1, f_t1, f_st2, f_t2], erp_file)
    by_pn = {r["Part Number"]: r for r in res.rows}

    for pn in ("ZTL432AQFTA", "GCJ31CR71H225KA12L", "ACX114YUQ-13R", "AC0603FR-07130KL", "LA.G6SP.02", "LY.G6SP.02"):
        assert by_pn[pn]["Durum"] == "UYGUN", f"{pn} unexpected: {by_pn[pn]}"

    # Genuine missing ST2L_C2 & ST2R_C1 in ERP must be caught cleanly
    cap_row = by_pn["AC0603KPX7R9BB102"]
    assert cap_row["Durum"] == "HATA"
    assert cap_row["Müşteri Qty"] == "14"
    assert cap_row["ERP Qty"] == "12"
    assert "ST2L_C2" in cap_row["Hata/Uyarı Durumu"]
    assert "ST2R_C1" in cap_row["Hata/Uyarı Durumu"]


def test_multi_file_ebom_with_project_name_and_filename_lr_resolution(tmp_path):
    """Filenames (StopTail1.xlsx, Turn2.xlsx) and in-sheet 'Project Name' (with 'RL' = Rear Lamp) resolve L+R pairs."""
    f_st1 = tmp_path / "StopTail1.xlsx"
    f_t1 = tmp_path / "opaque_upload_01.xlsx"
    f_t2 = tmp_path / "Turn2.xlsx"
    erp_file = tmp_path / "BOMT01.xlsx"

    _write_book(f_st1, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
    ])
    wb = Workbook()
    ws = wb.active
    ws.title = "E-BOM"
    ws.append(["Part Number", "Description", "Quantity", "Designator"])
    ws.append(["AC0603FR-07130KL", "RES 130K 0603", 1, "R26"])
    ws.append(["AC0603FR-07140KL", "RES 140K 0603", 1, "R27"])
    ws.append([None, None, None, None])
    ws.append(["Project Name", "MAN RL Upper Turn1", None, None])
    wb.save(f_t1)
    wb.close()

    _write_book(f_t2, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["LY.G6SP.02", "Yellow LED", 1, "LED1"],
    ])
    _write_book(erp_file, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 4, "ST1L_B1, ST1R_B1, ST1L_B2, ST1R_B2"],
        ["AC0603FR-07130KL", "RES 130K 0603", 2, "T1L_R26, T1R_R26"],
        ["AC0603FR-07140KL", "RES 140K 0603", 2, "T1L_R27, T1R_R27"],
        ["LY.G6SP.02", "Yellow LED", 2, "T2L_LED1, T2R_LED1"],
    ])

    res = compare_workbooks([f_st1, f_t1, f_t2], erp_file)
    for row in res.rows:
        assert row["Durum"] == "UYGUN", f"Unexpected issue on {row['Part Number']}: {row['Hata/Uyarı Durumu']}"


def test_explicit_separate_left_and_right_files_are_not_doubled(tmp_path):
    """When customer provides separate Left and Right files, each maps to its single side without doubling."""
    f_left = tmp_path / "StopTail1_L.xlsx"
    f_right = tmp_path / "StopTail1_R.xlsx"
    erp_file = tmp_path / "BOMT01.xlsx"

    _write_book(f_left, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 1, "R1"],
    ])
    _write_book(f_right, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 1, "R1"],
    ])
    _write_book(erp_file, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 4, "ST1L_B1, ST1R_B1, ST1L_B2, ST1R_B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 2, "ST1L_R1, ST1R_R1"],
    ])

    # Both L and R supplied -> total matches ERP (4 and 2), NOT doubled to 8 and 4
    res_both = compare_workbooks([f_left, f_right], erp_file)
    for row in res_both.rows:
        assert row["Durum"] == "UYGUN", f"Unexpected: {row}"

    # Only L supplied explicitly -> maps to ST1L only, so missing ST1R is caught
    res_left_only = compare_workbooks([f_left], erp_file)
    by_pn = {r["Part Number"]: r for r in res_left_only.rows}
    assert by_pn["ZTL432AQFTA"]["Durum"] == "HATA"
    assert by_pn["ZTL432AQFTA"]["Müşteri Qty"] == "2"
    assert by_pn["ZTL432AQFTA"]["ERP Qty"] == "4"


def test_two_opaque_duplicate_side_files_split_across_lr_pair_without_quadrupling(tmp_path):
    """Two identically structured opaque files matching the same L/R ERP pair split into L and R (2x, not 4x)."""
    f_a = tmp_path / "side_a.xlsx"
    f_b = tmp_path / "side_b.xlsx"
    erp_file = tmp_path / "BOMT01.xlsx"

    _write_book(f_a, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 1, "R1"],
    ])
    _write_book(f_b, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 2, "B1, B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 1, "R1"],
    ])
    _write_book(erp_file, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["ZTL432AQFTA", "Voltage Ref SOT23", 4, "ST1L_B1, ST1R_B1, ST1L_B2, ST1R_B2"],
        ["AC0603FR-0710KL", "RES 10K 0603", 2, "ST1L_R1, ST1R_R1"],
    ])

    res = compare_workbooks([f_a, f_b], erp_file)
    for row in res.rows:
        assert row["Durum"] == "UYGUN", f"Unexpected: {row}"


def test_universal_lr_naming_variants_bare_lr_lh_rh_infix_and_suffix(tmp_path):
    """Auto-detect L/R symmetry for L_/R_, LH_/RH_, FOG_L_/FOG_R_, and suffix _L/_R ERP conventions."""
    variants = [
        ("bare_lr", "L_R1, R_R1, L_R2, R_R2", "L_C1, R_C1"),
        ("lh_rh", "LH_R1, RH_R1, LH_R2, RH_R2", "LH_C1, RH_C1"),
        ("infix_lr", "FOG_L_R1, FOG_R_R1, FOG_L_R2, FOG_R_R2", "FOG_L_C1, FOG_R_C1"),
        ("suffix_lr", "R1_L, R1_R, R2_L, R2_R", "C1_L, C1_R"),
    ]
    for name, r_refs, c_refs in variants:
        cust = tmp_path / f"cust_{name}.xlsx"
        erp = tmp_path / f"erp_{name}.xlsx"
        _write_book(cust, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
            ["RC0603FR-0710KL", "RES 10K 0603", 2, "R1, R2"],
            ["AC0603KRX7R9BB104", "CAP 100nF 50V 0603", 1, "C1"],
        ])
        _write_book(erp, "ERP", ["Part Number", "Description", "Qty", "Part"], [
            ["RC0603FR-0710KL", "RES 10K 0603 SMD", 4, r_refs],
            ["AC0603KRX7R9BB104", "CAP 100nF 50V 0603 SMD", 2, c_refs],
        ])
        res = compare_workbooks(cust, erp)
        for row in res.rows:
            assert row["Durum"] == "UYGUN", f"Variant {name} failed on {row['Part Number']}: {row['Hata/Uyarı Durumu']}"


def test_non_mirror_prefixes_ending_in_l_and_r_are_not_falsely_paired(tmp_path):
    """Unrelated boards whose prefixes happen to end in L and R (e.g. CL vs CR) must NOT be paired or doubled."""
    f_cl = tmp_path / "CL.xlsx"
    f_cr = tmp_path / "CR.xlsx"
    erp_file = tmp_path / "ERP.xlsx"

    _write_book(f_cl, "BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["MCU-001", "STM32 MCU", 1, "U1"],
        ["RC0603FR-0710KL", "RES 10K 0603", 2, "R1, R2"],
    ])
    _write_book(f_cr, "BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["CHG-IC-002", "Charger IC", 1, "U10"],
        ["IND-10UH", "Inductor 10uH", 2, "L10, L11"],
    ])
    _write_book(erp_file, "ERP", ["Part Number", "Description", "Qty", "Part"], [
        ["MCU-001", "STM32 MCU SMD", 1, "CL_U1"],
        ["RC0603FR-0710KL", "RES 10K 0603 SMD", 2, "CL_R1, CL_R2"],
        ["CHG-IC-002", "Charger IC SMD", 1, "CR_U10"],
        ["IND-10UH", "Inductor 10uH SMD", 2, "CR_L10, CR_L11"],
    ])

    res = compare_workbooks([f_cl, f_cr], erp_file)
    for row in res.rows:
        assert row["Durum"] == "UYGUN", f"Unexpected false L/R pairing on {row['Part Number']}: {row['Hata/Uyarı Durumu']}"


def test_different_led_color_mpns_la_vs_ly_not_silently_merged_in_split_rows(tmp_path):
    """ERP merging customer Amber (LA.G6SP.02) and Yellow (LY.G6SP.02) LEDs under LA G6SP.02 must flag HATA."""
    f_fog = tmp_path / "Fog1.xlsx"
    f_turn = tmp_path / "TurnRev1.xlsx"
    erp_file = tmp_path / "BOMT01.xlsx"

    _write_book(f_fog, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["LA.G6SP.02", "LED LA.G6SP.02 (8E5F-G3R3-24) AECQ", 3, "LED1, LED2, LED3"],
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 3, "C1, C2, C3"],
    ])
    _write_book(f_turn, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["LY.G6SP.02", "LED LY.G6SP.02 (8D5F-G3R3-56) AECQ", 3, "LED7, LED8, LED9"],
        ["AC0603KPX7R9BB102", "CAP 1nF 50V 0603", 3, "C31, C32, C33"],
    ])
    _write_book(erp_file, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["LA G6SP.02 BIN: 5F", "SMD 6-SMD, Amber, BIN: 5F, Q65113A6948, AEC-Q102, Osram", 6,
         "F1_LED1, F1_LED2, F1_LED3, TR1_LED7, TR1_LED8, TR1_LED9"],
        ["AC0603KPX7R9BB102", "SMD 0603 Package, 1000pF, 50V, X7R", 6,
         "F1_C1, F1_C2, F1_C3, TR1_C31, TR1_C32, TR1_C33"],
    ])

    res = compare_workbooks([f_fog, f_turn], erp_file)
    by_pn = {r["Part Number"]: r for r in res.rows}

    assert by_pn["AC0603KPX7R9BB102"]["Durum"] == "UYGUN"
    assert "LA.G6SP.02" in by_pn and "LY.G6SP.02" in by_pn, f"Expected separate LA & LY rows, got: {list(by_pn)}"
    assert by_pn["LA.G6SP.02"]["Durum"] == "HATA"
    assert by_pn["LA.G6SP.02"]["Müşteri Qty"] == "3"
    assert by_pn["LA.G6SP.02"]["ERP Qty"] == "6"
    assert "LY.G6SP.02" in by_pn["LA.G6SP.02"]["Hata/Uyarı Durumu"]
    assert by_pn["LY.G6SP.02"]["Durum"] == "HATA"
    assert "Sistemde Yok" in by_pn["LY.G6SP.02"]["Hata/Uyarı Durumu"]
    assert "LA.G6SP.02" in by_pn["LY.G6SP.02"]["Hata/Uyarı Durumu"]


def test_direct_refdes_match_la_vs_ly_led_color_conflict_is_hata(tmp_path):
    """Direct RefDes pairing of LY.G6SP.02 (Yellow) against LA G6SP.02 (Amber) must classify as HATA."""
    cust = tmp_path / "cust_led.xlsx"
    erp = tmp_path / "erp_led.xlsx"
    _write_book(cust, "E-BOM", ["Part Number", "Description", "Quantity", "Designator"], [
        ["LY.G6SP.02", "SMD 6-SMD LED AECQ", 2, "LED1, LED2"],
    ])
    _write_book(erp, "BOMT01", ["Part Number", "Value", "Qty", "Part"], [
        ["LA G6SP.02 BIN: 5F", "SMD 6-SMD, Amber, BIN: 5F, Osram", 2, "LED1, LED2"],
    ])

    res = compare_workbooks(cust, erp)
    assert len(res.rows) == 1
    row = res.rows[0]
    assert row["Durum"] == "HATA"
    assert "Renk farklı" in row["Hata/Uyarı Durumu"]



