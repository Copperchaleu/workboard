"""Excel export for selected projects and their timeline entries."""

from datetime import date
from decimal import Decimal
from io import BytesIO
import re

from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from .store import KINDS, StoreError


_PROGRESS_COLUMNS = (
    ("项目名称", 27), ("项目编号", 17), ("发生日期", 14), ("所属阶段", 18),
    ("记录标题", 24), ("业务节点", 16), ("进展内容", 58), ("回款金额（万元）", 22),
    ("承诺付款日期", 19), ("庭期", 14),
)
_PROJECT_COLUMNS = (
    ("项目名称", 29), ("项目编号", 17), ("所属主体", 24), ("对方单位", 26),
    ("当前阶段", 18), ("优先级", 13), ("星标", 9), ("进展条数", 13),
)
_HEADER_FILL = PatternFill(fill_type="solid", fgColor="FF304760")
_HEADER_FONT = Font(bold=True, color="FFFFFFFF")
_HEADER_ALIGNMENT = Alignment(vertical="center")
_BODY_ALIGNMENT = Alignment(vertical="top", wrap_text=True)
_DATE_ALIGNMENT = Alignment(horizontal="center", vertical="top")
_MAX_ROWS = 1_048_576
_MAX_TEXT_LENGTH = 32_767
_MAX_LINE_FEEDS = 253
_EARLIEST_EXCEL_DATE = date(1900, 1, 1)
_INVALID_XML_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_OOXML_ESCAPE_SPLIT = re.compile(r"(?<=_[xX])(?=[0-9a-fA-F]{4}_)")
_PAYMENT_AMOUNT = re.compile(r"[0-9]+(?:\.[0-9]{1,6})?")


def _excel_text(value: str) -> str:
    value = _INVALID_XML_CHARACTERS.sub("", value).replace("\r\n", "\n").replace("\r", "\n")
    if len(value) > _MAX_TEXT_LENGTH // 2:
        # Count supplementary characters as two UTF-16 units without splitting one.
        value = value.encode("utf-16-le")[:_MAX_TEXT_LENGTH * 2].decode("utf-16-le", errors="ignore")
    if value.count("\n") > _MAX_LINE_FEEDS:
        lines = value.split("\n", _MAX_LINE_FEEDS)
        lines[-1] = lines[-1].replace("\n", " ")
        value = "\n".join(lines)
    return value


def _excel_date(value: str | None) -> date | str | None:
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return value
    if parsed < _EARLIEST_EXCEL_DATE or parsed.isoformat() != value:
        return value
    return parsed


def _excel_payment(value: str | None) -> Decimal | str | None:
    if not value:
        return None
    if not _PAYMENT_AMOUNT.fullmatch(value):
        return value
    amount = Decimal(value)
    # Excel retains at most 15 significant digits in a numeric cell.
    if amount.adjusted() > 307 or amount != Decimal(format(amount, ".15g")):
        return value
    return amount


def _prepare_sheet(sheet: Worksheet, columns: tuple[tuple[str, int], ...], data_rows: int) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{data_rows + 1}"
    sheet.row_dimensions[1].height = 24
    for column, (label, width) in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=column, value=label)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = _HEADER_ALIGNMENT
        sheet.column_dimensions[cell.column_letter].width = width


def _write_row(sheet: Worksheet, row: int, values: tuple) -> None:
    for column, value in enumerate(values, start=1):
        if isinstance(value, str):
            value = _excel_text(value) or None
            if value:
                # A literal _xNNNN_ sequence would otherwise be decoded by Excel.
                text_runs = _OOXML_ESCAPE_SPLIT.split(value)
                if len(text_runs) > 1:
                    value = CellRichText(text_runs)
        if value is None:
            continue
        cell = sheet.cell(row=row, column=column, value=value)
        cell.alignment = _BODY_ALIGNMENT
        if isinstance(value, (str, CellRichText)):
            # Explicit string cells preserve IDs, formula-like text and error literals.
            cell.data_type = "s"
        elif isinstance(value, date):
            cell.alignment = _DATE_ALIGNMENT
            cell.number_format = "yyyy-mm-dd"
        elif isinstance(value, Decimal):
            places = -value.as_tuple().exponent
            cell.number_format = "#,##0" + (("." + "0" * places) if places else "")


def build_progress_workbook(entries: list[tuple[dict, list[dict]]], start_date: str, end_date: str) -> bytes:
    """Encode the projects and their already-filtered progress in their supplied order."""
    activity_count = sum(len(activities) for _, activities in entries)
    if max(len(entries), activity_count) >= _MAX_ROWS:
        raise StoreError("导出数据超出 Excel 单张工作表的行数上限，请缩小日期范围或减少所选项目。")

    workbook = Workbook()
    workbook.properties.title = "项目进展"
    workbook.properties.subject = _excel_text(f"{start_date} 至 {end_date}")
    progress_sheet = workbook.active
    progress_sheet.title = "项目进展"
    project_sheet = workbook.create_sheet("项目清单")
    _prepare_sheet(progress_sheet, _PROGRESS_COLUMNS, activity_count)
    _prepare_sheet(project_sheet, _PROJECT_COLUMNS, len(entries))

    progress_row = 2
    for project_row, (project, activities) in enumerate(entries, start=2):
        title, number = project["title"], project["project_number"]
        _write_row(project_sheet, project_row, (
            title, number, project["subject"], project["company"], (project["current_stage"] or {}).get("name"),
            project["priority"], "是" if project["starred"] else "否", len(activities),
        ))
        for item in activities:
            stage = ((item.get("stage") or {}).get("name") or (item.get("to_stage") or {}).get("name")
                     or KINDS.get(item.get("record_kind")))
            hearing = item.get("appointment_date")
            if not hearing and item["type"] in ("hearing", "appointment", "project_appointment"):
                hearing = item["date"]
            _write_row(progress_sheet, progress_row, (
                title, number, _excel_date(item["date"]), stage, item["title"], item.get("category"), item["note"],
                _excel_payment(item.get("payment")), _excel_date(item.get("promise_date")), _excel_date(hearing),
            ))
            progress_row += 1

    with BytesIO() as buffer:
        workbook.save(buffer)
        return buffer.getvalue()
