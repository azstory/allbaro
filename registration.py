import datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import queue
import re
import secrets
import threading
import tempfile
import time
from urllib.parse import urljoin, urlsplit

LOGIN = "https://www.allbaro.or.kr/siren/cc/li/idxCcLiIgtSirenLgn.do"
SITE = re.compile(r"^https://(?:www\.)?allbaro\.or\.kr/siren/")
POPUP = re.compile(r"/cc/ee/ccee[il]oteqpmnsubsendpop\.do(?:[?#]|$)", re.I)
INPUT_PATH = "/siren/cc/ee/ccEeIotEqpmnSubSendPop.do"
WEIGHING_PATH = "/siren/cc/ee/idxCcEeIotEqpmnSttusList.do"
CONTROL = 'input:not([type]),input[type="text"],input[type="date"],input[type="number"]'


def validated(raw):
    fields = {}
    patterns = {"date": r"20\d{2}-\d{2}-\d{2}", "received": r"20\d{2}-\d{2}-\d{2}",
                "time": r"(?:[01]\d|2[0-3]):[0-5]\d",
                "vehicle": r"(?:[가-힣]{2,3})?(?:\d{1,3}[가-힣])?\d{4}",
                "gross": r"[1-9]\d{0,6}"}
    for key, pattern in patterns.items():
        value = raw.get(key) if isinstance(raw, dict) else None
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError("계량일시·인수일자·차량번호·총중량을 확인하세요.")
        fields[key] = value
    for key in ("date", "received"):
        datetime.date.fromisoformat(fields[key])
    if isinstance(raw, dict) and raw.get("net") is not None:
        net = raw["net"]
        if not isinstance(net, str) or not re.fullmatch(r"[1-9][0-9]{0,6}", net) or int(net) > int(fields["gross"]):
            raise ValueError("전표 실중량을 확인하세요.")
        fields["net"] = net
    return fields


def plate(value):
    return re.sub(r"[^가-힣0-9]", "", value)


def same_manifest_vehicle(actual, expected):
    actual = plate(actual)
    if actual == expected:
        return True
    # The dropdown and lookup grid can render the same plate with or without its region.
    local = r"\d{2,3}[가-힣]\d{4}"
    regional = r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주)"
    return any(re.fullmatch(local, short) and re.fullmatch(regional + re.escape(short), long)
               for short, long in ((actual, expected), (expected, actual)))


def confirmed_vehicle(expected, native, labels):
    expected = plate(expected)
    native = plate(native)
    visible = [plate(label) for label in labels if label.strip()]
    # A custom dropdown may display a valid selection while its backing select
    # shows a placeholder. An explicit different plate still blocks saving.
    if native not in ("", "전체", "선택", "선택하세요", "차량번호선택") and not same_manifest_vehicle(native, expected):
        return False
    if visible:
        return all(same_manifest_vehicle(value, expected) for value in visible)
    return same_manifest_vehicle(native, expected)


def matching_rows(rows, received, vehicle):
    return [index for index, row in enumerate(rows)
            if row["received"].strip() == received and same_manifest_vehicle(row["vehicle"], vehicle)
            and re.fullmatch(r"\d+", row["number"].strip())]


def only(locator, label):
    visible = [item for item in locator.all() if item.is_visible()]
    if len(visible) != 1:
        raise ValueError(f"올바로 화면에서 ‘{label}’을 하나로 확인하지 못했습니다.")
    return visible[0]


def button(scope, label):
    return only(scope.get_by_role("button", name=label, exact=True)
                .or_(scope.get_by_role("link", name=label, exact=True)), label)


def row(scope, label):
    cell = scope.locator("th,td").filter(has_text=re.compile(r"^\s*[*＊]?\s*" + re.escape(label) + r"\s*[*＊]?\s*$"))
    return only(scope.locator("tr").filter(has=cell), label)


def set_value(control, value):
    control.evaluate("""(element, value) => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(element, value);
        element.dispatchEvent(new Event('input', {bubbles:true}));
        element.dispatchEvent(new Event('change', {bubbles:true}));
    }""", value)
    if control.input_value().replace(",", "") != value:
        raise ValueError("올바로 화면에 입력값이 반영되지 않았습니다.")


def select_option(select, matches, label):
    options = select.locator("option").evaluate_all(
        "(items) => items.filter(item => !item.disabled).map(item => [item.value,item.text.trim()])")
    found = [(value, text) for value, text in options if value and matches(value, text)]
    if len(found) != 1:
        raise ValueError(f"‘{label}’ 목록에서 일치하는 항목이 한 건이어야 합니다.")
    value, text = found[0]
    select.select_option(value=value)
    if select.input_value() != value:
        raise ValueError(f"‘{label}’ 선택을 확인하지 못했습니다.")
    return text


def select_vehicle_in_form(page, field, select, vehicle):
    widgets = field.locator(".select2-selection:visible, .select2-choice:visible, .chosen-single:visible, "
                            "button.dropdown-toggle:visible, [role=combobox]:not(select):visible")
    triggers = [item for item in widgets.all() if item.is_visible()]
    # Some widgets put the combobox role on a wrapper around the clickable selection.
    known = field.locator(".select2-selection:visible, .select2-choice:visible, .chosen-single:visible, button.dropdown-toggle:visible")
    if known.count():
        triggers = known.all()
    if not triggers:
        if select.is_visible():
            options = select.locator("option").evaluate_all(
                "(items) => items.map(item => [item.value, item.text.trim(), item.disabled, item.selected])")
            placeholders = [code for code, label, disabled, _ in options
                            if not disabled and label in ("전체", "선택", "선택하세요")]
            if len(placeholders) == 1 and any(selected and plate(label) == plate(vehicle)
                                              for _, label, _, selected in options):
                select.select_option(value=placeholders[0])
        return select_option(select, lambda code, name: plate(name) == plate(vehicle), "차량번호")
    if len(triggers) != 1:
        raise ValueError("차량번호 드롭다운을 하나로 확인하지 못했습니다.")
    trigger = triggers[0]
    options = page.locator(
        ".select2-results__option:visible, .select2-result-selectable .select2-result-label:visible, "
        ".chosen-results .active-result:visible, .bootstrap-select .dropdown-menu a:visible, "
        "[role=option]:not(option):visible"
    )

    def open_options():
        if not options.count() and trigger.get_attribute("aria-expanded") != "true":
            trigger.click()

    open_options()
    wait_for_portal_items(lambda: options.all(), timeout=5)
    selected = select.locator("option:checked")
    if selected.count() == 1 and plate(selected.text_content()) == plate(vehicle):
        reset = options.filter(has_text=re.compile(r"^\s*(?:전체|선택|선택하세요)\s*$"))
        if reset.count() == 1 and reset.get_attribute("aria-disabled") != "true":
            reset.click()
            open_options()
    option_text = re.compile(r"^\s*" + r"\s*".join(map(re.escape, plate(vehicle))) + r"\s*$")
    matches = wait_for_portal_items(lambda: options.filter(has_text=option_text).all(), timeout=5)
    if len(matches) != 1 or matches[0].get_attribute("aria-disabled") == "true":
        raise ValueError("드롭다운에서 선택할 차량번호를 하나로 확인하지 못했습니다.")
    matches[0].click()
    chosen = select.locator("option:checked").text_content(timeout=3000).strip()
    if plate(chosen) != plate(vehicle):
        raise ValueError("올바로 화면에서 차량번호 재선택이 반영되지 않았습니다.")
    return chosen


def read_manifest_records(page, state, reselect_vehicle=None, *, allow_empty=False):
    state["step"] = "인계서번호 입력칸 확인"
    manifest = row(page, "인계서번호")
    number = only(manifest.locator(CONTROL), "인계서번호")
    if number.input_value().strip():
        raise ValueError("새 대체전송 입력창을 열고 다시 요청하세요. 기존 인계서가 이미 선택돼 있습니다.")

    def visible_titles():
        headings = page.get_by_role("heading", name="인계서번호 조회", exact=True)
        return [item for item in headings.all() if item.is_visible()]

    titles = visible_titles()
    if not titles:
        state["step"] = "인계서번호 옆 조회 버튼 누르기"
        button(manifest, "조회").click(no_wait_after=True)
        state["step"] = "인계서 조회창 표시 확인"
        vehicle_notice = page.get_by_text(
            re.compile(r"^\s*차량번호를\s*선택해\s*주세요\.?\s*$"))
        for attempt in range(2 if reselect_vehicle else 1):
            def lookup_response():
                return visible_titles() or [item for item in vehicle_notice.all() if item.is_visible()]

            opened = wait_for_portal_items(lookup_response, timeout=10)
            titles = visible_titles()
            if titles or not opened:
                break
            if len(opened) != 1 or not reselect_vehicle or attempt:
                raise ValueError("올바로가 차량번호 선택을 받아들이지 않았습니다. 대체전송 입력창에서 차량번호를 확인하세요.")
            panel = opened[0].locator(
                "xpath=ancestor::*[.//button[normalize-space(.)='확인'] or .//a[normalize-space(.)='확인']][1]")
            button(panel, "확인").click()
            opened[0].wait_for(state="hidden", timeout=5000)
            reselect_vehicle()
            button(manifest, "조회").click(no_wait_after=True)
    if len(titles) != 1:
        raise ValueError(f"화면에 열린 인계서번호 조회창을 하나로 확인하지 못했습니다. 열린 조회창: {len(titles)}개.")
    title = titles[0]

    state["step"] = "인계서 조회 결과 읽기"
    # Grid widgets may render header and data rows in different tables.
    rows = page.locator("tr, [role=row], div")
    read_grid = r"""(rows) => {
        const visible = element => element.getClientRects().length &&
            getComputedStyle(element).visibility === 'visible';
        const explicitCells = 'td, th, [role=cell], [role=gridcell], [role=columnheader]';
        const cells = row => {
            const common = [...row.children].filter(cell => cell.matches(explicitCells));
            if (common.length) return common;
            return row.matches('div, [role=row]') && row.children.length >= 4
                ? [...row.children] : [];
        };
        const headers = rows.filter(visible).map(row => {
            const fields = cells(row);
            const labels = fields.map(cell => cell.textContent.replace(/[\s\u200b\ufeff]/g, ''));
            const cols = [
                labels.findIndex(label => ['인계번호', '인계서번호'].includes(label)),
                labels.indexOf('인수일자'), labels.indexOf('차량번호')
            ];
            const amount = labels.indexOf('배출자인계량');
            const unit = labels.indexOf('단위');
            let select = labels.indexOf('선택');
            if (select < 0 && labels[0] === '' &&
                fields[0]?.querySelector('input[type=checkbox], [role=checkbox]')) select = 0;
            return {row, cols, select, amount, unit, width: labels.length};
        }).filter(header => header.cols.every(col => col >= 0) && header.select >= 0);
        if (headers.length !== 1) return readIBSheet();
        const {row, cols, select, amount, unit, width} = headers[0];
        for (let scope = row.parentElement; scope && scope !== document.body; scope = scope.parentElement) {
            const records = rows.flatMap((candidate, index) => {
                if (!scope.contains(candidate) || !visible(candidate)) return [];
                const fields = cells(candidate);
                const values = fields.map(cell => cell.textContent.trim());
                if (values.length !== width) return [];
                const [number, received, vehicle] = cols.map(col => values[col]);
                if (!/^\d+$/.test(number) || !/^\d{4}-\d{2}-\d{2}$/.test(received)) return [];
                return [{index, select: [...candidate.children].indexOf(fields[select]),
                         numberCell: [...candidate.children].indexOf(fields[cols[0]]),
                         vehicleCell: [...candidate.children].indexOf(fields[cols[2]]), number, received, vehicle, amount: values[amount] || "", unit: values[unit] || ""}];
            });
            if (records.length) return records;
        }
        return readIBSheet();

        function readIBSheet() {
            const grids = [...document.querySelectorAll('.GridMain')].filter(visible);
            const identified = grids.flatMap(grid => {
                const gridRows = rows.filter(row => row.closest('.GridMain') === grid);
                const center = cell => {
                    const rect = cell.getBoundingClientRect();
                    return rect.left + rect.width / 2;
                };
                const labels = new Map();
                for (const cell of grid.querySelectorAll('td, th, [role=columnheader]')) {
                    if (!visible(cell) || cells(cell.parentElement).every(item => item !== cell)) continue;
                    const label = cell.textContent.replace(/[\s\u200b\ufeff]/g, '');
                    const key = label === '인계서번호' ? '인계번호' : label;
                    if (['인계번호', '인수일자', '차량번호', '선택', '배출자인계량', '단위'].includes(key)) {
                        if (!labels.has(key)) labels.set(key, new Set());
                        labels.get(key).add(Math.round(center(cell)));
                    }
                }
                if (['인계번호', '인수일자', '차량번호'].some(label => labels.get(label)?.size !== 1)) return [];
                const column = label => [...(labels.get(label) || [])][0];
                const records = gridRows.flatMap(candidate => {
                    if (!visible(candidate)) return [];
                    const fields = cells(candidate).filter(visible);
                    const cellAt = label => fields.find(cell => {
                        const rect = cell.getBoundingClientRect();
                        return rect.left <= column(label) && column(label) < rect.right;
                    });
                    const number = cellAt('인계번호')?.textContent.trim() || '';
                    const received = cellAt('인수일자')?.textContent.trim() || '';
                    const vehicle = cellAt('차량번호')?.textContent.trim() || '';
                    if (!/^\d+$/.test(number) || !/^\d{4}-\d{2}-\d{2}$/.test(received) || !vehicle) return [];
                    const selection = labels.get('선택')?.size === 1 ? cellAt('선택') : fields.find(cell =>
                        cell.querySelector('input[type=checkbox], [role=checkbox], [class*="Bool"]') ||
                        cell.matches('[class*="Bool"]'));
                    if (!selection) return [];
                    return [{index: rows.indexOf(candidate), select: [...candidate.children].indexOf(selection),
                             numberCell: [...candidate.children].indexOf(cellAt('인계번호')),
                             vehicleCell: [...candidate.children].indexOf(cellAt('차량번호')),
                             number, received, vehicle,
                             amount: labels.get('배출자인계량')?.size === 1 ? cellAt('배출자인계량')?.textContent.trim() : '',
                             unit: labels.get('단위')?.size === 1 ? cellAt('단위')?.textContent.trim() : ''}];
                });
                return records.length ? [records] : [];
            });
            return identified.length === 1 ? identified[0] : [];
        }
    }"""
    deadline = time.monotonic() + 8
    records = rows.evaluate_all(read_grid)
    while not records and time.monotonic() < deadline:
        time.sleep(0.2)
        records = rows.evaluate_all(read_grid)
    if not records and allow_empty:
        panel = title.locator(
            "xpath=ancestor::*[.//button[normalize-space(.)='선택'] or .//a[normalize-space(.)='선택']][1]")
        empty = panel.get_by_text(re.compile(
            r"^\s*(조회된 (데이터|자료|내역)가 없습니다|조회 결과가 없습니다|총\s*0\s*건)\.?\s*$"))
        if any(item.is_visible() for item in empty.all()):
            return rows, title, []
    if not records:
        grid_info = title.evaluate(r"""element => {
            const normalize = text => (text || '').replace(/\s/g, '');
            let dialog = element.parentElement;
            while (dialog && ![...dialog.querySelectorAll('a, button')].some(
                button => normalize(button.textContent) === '선택')) dialog = dialog.parentElement;
            dialog ||= document.body;
            const nodes = [...dialog.querySelectorAll('*')];
            const visible = node => node.getClientRects().length && getComputedStyle(node).visibility === 'visible';
            const count = selector => [...dialog.querySelectorAll(selector)].filter(visible).length;
            const classes = [...new Set(nodes.flatMap(node => [...node.classList])
                .filter(name => /grid|sheet|wijmo|realgrid|tui|ag-row|dhx|x-grid/i.test(name) &&
                    /^[A-Za-z0-9_-]{1,45}$/.test(name)))].slice(0, 8);
            const headings = ['인계번호', '인수일자', '차량번호'].filter(label =>
                nodes.some(node => visible(node) && normalize(node.textContent) === label));
            return {
                rows: count('tr, [role=row]'), frames: count('iframe'), canvases: count('canvas'),
                headings: headings.join('/') || '없음', classes: classes.join('/') || '없음'
            };
        }""")
        raise ValueError(
            f"조회 결과 행을 읽지 못했습니다. 표 행 {grid_info['rows']}개 · "
            f"프레임 {grid_info['frames']}개 · 캔버스 {grid_info['canvases']}개 · "
            f"확인된 열 {grid_info['headings']} · 그리드 구조 {grid_info['classes']}."
        )
    return rows, title, records


def manifest_kg(record):
    amount = record.get("amount") or ""
    if (record.get("unit") or "").strip().lower() != "kg":
        return None
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.0+)?", amount):
        return None
    return int(amount.split(".")[0].replace(",", ""))


def choose_manifest(page, fields, vehicle, state, reselect_vehicle=None, *, retry_vehicle=True, expected_manifest=None):
    rows, title, records = read_manifest_records(page, state, reselect_vehicle)
    matches = matching_rows(records, fields["received"], vehicle)
    if matches and fields.get("net"):
        net = int(fields["net"])
        matches = [index for index in matches if manifest_kg(records[index]) == net]
        if len(matches) != 1:
            raise ValueError(f"전표 실중량 {net:,} kg과 배출자 인계량이 일치하는 인계서가 {len(matches)}건이라 등록을 멈췄습니다.")
    if len(matches) != 1:
        raise ValueError(f"조회 결과 {len(records)}건 중 인수일자와 차량번호가 일치하는 인계서가 한 건이어야 합니다.")
    record = records[matches[0]]
    if expected_manifest is not None and record["number"] != expected_manifest:
        raise ValueError("다시 조회한 인계서가 처음 선택한 번호와 달라 저장을 멈췄습니다.")
    state["step"] = "일치하는 인계서 행 선택"
    cells = rows.nth(record["index"]).locator(":scope > *")
    def verify_row():
        if (cells.nth(record["numberCell"]).text_content(timeout=1500).strip() != record["number"]
                or plate(cells.nth(record["vehicleCell"]).text_content(timeout=1500)) != plate(record["vehicle"])):
            raise ValueError("조회 결과 행이 바뀌어 인계서 선택을 멈췄습니다.")

    verify_row()
    cells.nth(record["vehicleCell"]).click()
    verify_row()
    state["step"] = "일치하는 인계서 행 체크"
    needs_manual_choice = False
    try:
        control = cells.nth(record["select"])
        native = control.locator('input[type=checkbox]:visible')
        widget = control.locator('[role=checkbox]:visible, [aria-checked]:visible')
        # IBSheet can render the checkbox as an icon inside the cell without a native input.
        sheet_off = control.locator('[class*="Bool0"]:visible')
        sheet_on = control.locator('[class*="Bool1"]:visible')
        if native.count() == 1:
            native.check()
        elif control.get_attribute("aria-checked") is not None:
            if control.get_attribute("aria-checked") != "true":
                control.click()
            if control.get_attribute("aria-checked") != "true":
                raise ValueError("인계서 체크박스가 선택되지 않았습니다.")
        elif widget.count() == 1 and widget.get_attribute("aria-checked") is not None:
            if widget.get_attribute("aria-checked") != "true":
                widget.click()
            if widget.get_attribute("aria-checked") != "true":
                raise ValueError("인계서 체크박스가 선택되지 않았습니다.")
        elif sheet_off.count() == 1 and not sheet_on.count():
            sheet_off.click()
            try:
                sheet_on.wait_for(state="visible", timeout=2500)
            except Exception as error:
                if type(error).__name__ != "TimeoutError":
                    raise
                raise ValueError("올바로 표에서 인계서 체크박스를 눌렀지만 체크 표시가 나타나지 않았습니다.") from error
        elif sheet_on.count() != 1:
            control.click()
    except Exception as error:
        if not isinstance(error, ValueError) and type(error).__name__ != "TimeoutError":
            raise
        needs_manual_choice = True
    verify_row()
    state["step"] = "인계서 조회창의 선택 버튼 누르기"
    panel = title.locator("xpath=ancestor::*[.//button[normalize-space(.)='선택'] or .//a[normalize-space(.)='선택']][1]")
    messages = []
    vehicle_notice_pattern = re.compile(r"^\s*차량번호를\s*선택해\s*주세요[.!]?\s*$")
    vehicle_notice = page.get_by_text(vehicle_notice_pattern)
    rejected_vehicle = False

    def read_dialog(dialog):
        messages.append(dialog.message)
        dialog.dismiss()

    page.on("dialog", read_dialog)
    selected = record["number"]
    try:
        if not needs_manual_choice:
            button(panel, "선택").click()
        state["step"] = "인계서번호 입력 반영 확인"

        def confirmed_number():
            if messages:
                return ["notice"]
            if any(item.is_visible() for item in vehicle_notice.all()):
                messages.append("차량번호를 선택해 주세요.")
                return ["notice"]
            notices = page.get_by_role("alertdialog").or_(page.get_by_role("alert"))
            headings = page.get_by_role("heading", name="안내", exact=True)
            for heading in headings.all():
                if heading.is_visible():
                    notices = notices.or_(heading.locator(
                        "xpath=ancestor::*[.//button[normalize-space(.)='확인'] or "
                        ".//a[normalize-space(.)='확인']][1]"))
            for notice in notices.all():
                if notice.is_visible():
                    message = " ".join(notice.inner_text().split())
                    if message:
                        messages.append(message)
                        return ["notice"]
            if title.is_visible():
                return []
            number = row(page, "인계서번호").locator(CONTROL).and_(page.locator("input:visible"))
            if number.count() != 1:
                return []
            actual = number.input_value(timeout=1000).strip()
            if actual and actual != selected:
                raise ValueError("입력창의 인계서번호가 조회 결과와 달라 저장을 멈췄습니다.")
            return [selected] if actual == selected else []

        confirmed = [] if needs_manual_choice else wait_for_portal_items(confirmed_number, timeout=10)
        if not confirmed and title.is_visible():
            amount = manifest_kg(record)
            weight = f" ({amount:,} kg)" if amount is not None else ""
            state["step"] = "PC에서 인계서 체크 대기"
            state.update(
                manual_manifest_check=True,
                message=(f"PC의 올바로 조회창에서 인계서 {selected}{weight} 행만 체크하고 "
                         "45초 안에 아래 ‘선택’을 누르세요.")
            )
            try:
                confirmed = wait_for_portal_items(confirmed_number, timeout=45)
            finally:
                state.pop("manual_manifest_check", None)
            if not confirmed:
                raise ValueError(f"인계서 {selected}{weight} 체크와 선택이 45초 안에 확인되지 않아 저장을 멈췄습니다.")
            if confirmed == [selected]:
                state["message"] = "인계서번호가 일치합니다. 사진 첨부와 저장을 진행합니다."
        if messages:
            message = " ".join(messages[0].split())
            rejected_vehicle = bool(retry_vehicle and reselect_vehicle and
                                    vehicle_notice_pattern.fullmatch(message) and not title.is_visible())
            if not rejected_vehicle:
                raise ValueError("올바로 안내: " + message[:250])
        if not confirmed:
            raise ValueError("선택한 인계서번호가 입력창에 반영되지 않아 저장을 멈췄습니다. "
                             "PC의 올바로 입력창에 열린 안내를 확인해 주세요.")
    finally:
        page.remove_listener("dialog", read_dialog)
    if rejected_vehicle:
        state["step"] = "차량번호 다시 선택 후 인계서 조회"
        visible = [item for item in vehicle_notice.all() if item.is_visible()]
        if visible:
            notice = only(vehicle_notice, "차량번호 선택 안내")
            confirmation = notice.locator(
                "xpath=ancestor::*[.//button[normalize-space(.)='확인'] or .//a[normalize-space(.)='확인']][1]")
            button(confirmation, "확인").click()
            notice.wait_for(state="hidden", timeout=5000)
        reselect_vehicle()
        return choose_manifest(page, fields, vehicle, state, reselect_vehicle,
                               retry_vehicle=False, expected_manifest=selected)
    return selected


REGISTRATION_ENTRY = re.compile(r"^[\s\u200b\ufeff]*" +
                                r"[\s\u200b\ufeff]*".join("대체전송입력") +
                                r"[\s\u200b\ufeff]*$")
WEIGHING_HEADING = re.compile(r"^\s*영상\s*정보\s*및\s*계량\s*값\s*$")


def portal_pages(context):
    return [page for page in context.pages if SITE.match(page.url)]


def weighing_frames(page):
    for frame in page.frames:
        if not SITE.match(frame.url):
            continue
        if urlsplit(frame.url).path.lower() == WEIGHING_PATH.lower():
            yield frame
            continue
        heading = frame.get_by_role("heading", name=WEIGHING_HEADING)
        if any(item.is_visible() for item in heading.all()):
            yield frame


def weighing_entries(pages):
    controls = []
    for page in pages:
        for frame in weighing_frames(page):
            locator = frame.get_by_role("button", name=REGISTRATION_ENTRY).or_(
                frame.get_by_role("link", name=REGISTRATION_ENTRY))
            matches = [item for item in locator.all() if item.is_visible()]
            if not matches:
                candidates = frame.locator("button, a, input[type=button], input[type=submit], [onclick], [role=button]")
                indices = candidates.evaluate_all(r"""elements => {
                    const normalize = text => (text || '').replace(/[\s\u200b\ufeff]/g, '');
                    return elements.flatMap((element, index) => {
                        const labels = [
                            element.innerText, element.value, element.title,
                            element.getAttribute('aria-label'), element.querySelector('img')?.alt
                        ];
                        return labels.some(label => normalize(label) === '대체전송입력') ? [index] : [];
                    });
                }""")
                matches = [item for index in indices if (item := candidates.nth(index)).is_visible()]
            if not matches:
                matches = [item for item in frame.get_by_text(REGISTRATION_ENTRY).all() if item.is_visible()]
            controls.extend(matches)
    return controls


def wait_for_portal_items(find, timeout=8):
    deadline = time.monotonic() + timeout
    while True:
        items = find()
        if items or time.monotonic() >= deadline:
            return items
        time.sleep(0.2)


def weighing_diagnostics(page):
    mode = "목록 화면 미확인"
    official_frames = [frame for frame in page.frames if SITE.match(frame.url)]
    if any(weighing_frames(page)):
        mode = "목록 주소 또는 제목 확인"
    routes = []
    matches = 0
    for frame in official_frames:
        filename = urlsplit(frame.url).path.rsplit("/", 1)[-1]
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,79}\.do", filename) and filename not in routes:
            routes.append(filename)
        matches += frame.locator("body").evaluate_all(r"""bodies => bodies.reduce((count, body) => {
            const text = body.textContent.replace(/[\s\u200b\ufeff]/g, '');
            return count + (text.match(/대체전송입력/g) || []).length;
        }, 0)""")
    route = ", ".join(routes[:4]) or "확인 불가"
    return f"PC 전용 Chrome 진단: {mode} · 경로 {route} · 페이지 원문에서 버튼명 {matches}회."


def open_weighing_input(context, list_page):
    target = urljoin(list_page.url, INPUT_PATH)
    page = context.new_page()
    opened = False
    try:
        page.goto(target, wait_until="domcontentloaded", timeout=12000)
        if not SITE.match(page.url) or not POPUP.search(page.url):
            return None
        kind = page.get_by_text("공인계량시설 계량정보", exact=True)
        manifest = page.get_by_text(re.compile(r"^\s*[*＊]?\s*인계서번호\s*[*＊]?\s*$"))
        kind.first.wait_for(state="visible", timeout=5000)
        if not SITE.match(page.url) or not POPUP.search(page.url):
            return None
        opened = any(item.is_visible() for item in manifest.all())
        return page if opened else None
    finally:
        if not opened and not page.is_closed():
            page.close()


def dismiss_home_notices(page):
    closed = 0
    for frame in page.frames:
        if not SITE.match(frame.url):
            continue
        closed += frame.evaluate(r"""() => {
            const visible = element => element.getClientRects().length &&
                getComputedStyle(element).visibility === 'visible';
            const normalize = text => (text || '').replace(/\s/g, '');
            const selector = 'button, a, input[type=button], [role=button]';
            const isClose = control => visible(control) &&
                normalize(control.value || control.textContent) === '닫기';
            let count = 0;
            for (const control of document.querySelectorAll(selector)) {
                if (!isClose(control)) continue;
                for (let footer = control.parentElement; footer && footer !== document.body; footer = footer.parentElement) {
                    const checkboxes = footer.querySelectorAll('input[type=checkbox]');
                    if (!checkboxes.length) continue;
                    const text = normalize(footer.textContent);
                    if (checkboxes.length > 1 || text.length > 50) break;
                    if (/하루동안이창을열지않습니다/.test(text) &&
                        [...footer.querySelectorAll(selector)].filter(isClose).length === 1) {
                        control.click();
                        count++;
                        break;
                    }
                }
            }
            return count;
        }""")
    return closed


def hover_home_menu(page, item):
    try:
        item.hover(timeout=3000)
    except Exception as error:
        if type(error).__name__ != "TimeoutError" or not dismiss_home_notices(page):
            raise
        item.hover(timeout=3000)


def open_weighing_from_menu(context, page):
    dismiss_home_notices(page)

    def visible_menu(label):
        return [item for item in page.get_by_text(label, exact=True).all() if item.is_visible()]

    links = visible_menu("영상정보 및 계량값")
    if not links:
        sections = visible_menu("현장정보")
        if len(sections) != 1:
            return []
        hover_home_menu(page, sections[0])
        links = wait_for_portal_items(lambda: visible_menu("영상정보 및 계량값"), timeout=2)
        if not links:
            groups = visible_menu("처리자 현장정보")
            if len(groups) != 1:
                return []
            hover_home_menu(page, groups[0])
            links = wait_for_portal_items(lambda: visible_menu("영상정보 및 계량값"), timeout=2)
    if len(links) != 1:
        return []
    target = links[0].locator("xpath=ancestor-or-self::*[self::a or self::button][1]")
    try:
        (target if target.count() == 1 else links[0]).click(timeout=5000, no_wait_after=True)
    except Exception:
        # A successful menu action can replace its own document.
        pass

    def find_entries():
        for tab in [page, *(tab for tab in portal_pages(context) if tab is not page)]:
            entries = weighing_entries([tab])
            if len(entries) == 1:
                return entries
        return []

    return wait_for_portal_items(find_entries)


def weighing_form_ready(page):
    heading = page.get_by_role("heading", name=re.compile(r"^\s*대체전송\s*입력\s*$"))
    kind = page.get_by_text(re.compile(r"^\s*공인\s*계량시설\s*계량\s*정보\s*$"))
    return any(item.is_visible() for item in heading.all()) and any(
        item.is_visible() for item in kind.all())


def find_form(context, state):
    state["step"] = "올바로 입력창 찾기"
    def forms():
        # Give Playwright a browser round trip to receive popup and navigation events.
        context.cookies()
        return [page for page in portal_pages(context)
                if POPUP.search(page.url) and weighing_form_ready(page)]

    open_forms = forms()
    if len(open_forms) == 1:
        return open_forms[0]
    if open_forms:
        raise ValueError("올바로 대체전송 입력창을 하나만 열어주세요.")

    entry = []
    for page in reversed(portal_pages(context)):
        candidates = weighing_entries([page])
        if len(candidates) == 1:
            entry = candidates
            break
    if not entry:
        state["step"] = "영상정보 및 계량값 목록 열기"
        page = next((page for page in portal_pages(context) if signed_in(page)), None)
        if page is None:
            raise ValueError("PC 전용 Chrome에서 올바로 로그인 상태를 확인하지 못했습니다. 도우미에서 다시 로그인해주세요.")
        page.goto(urljoin(page.url, WEIGHING_PATH), wait_until="commit", timeout=20000)
        if LOGIN_PATH.search(page.url):
            raise ValueError("올바로 로그인 세션이 만료됐습니다. 도우미에서 다시 로그인해주세요.")
        state["step"] = "목록의 대체전송입력 버튼 확인"
        entry = wait_for_portal_items(lambda: weighing_entries([page]), timeout=15)
        if not entry and LOGIN_PATH.search(page.url):
            raise ValueError("올바로 로그인 세션이 만료됐습니다. 도우미에서 다시 로그인해주세요.")
        if not entry and not any(weighing_frames(page)):
            state["step"] = "올바로 메인 화면에서 현장정보 메뉴 열기"
            entry = open_weighing_from_menu(context, page)
        if not entry:
            state["step"] = "공식 대체전송 입력창 직접 열기"
            try:
                direct_form = open_weighing_input(context, page)
            except Exception as error:
                raise ValueError("목록에 버튼이 없고 공식 입력창 직접 열기도 실패했습니다. " +
                                 weighing_diagnostics(page)) from error
            if direct_form is not None:
                return direct_form
            raise ValueError("목록에 버튼이 없고 직접 연 주소에서도 대체전송 입력 양식을 확인하지 못했습니다. " +
                             weighing_diagnostics(page))
    if len(entry) != 1:
        raise ValueError(f"올바로 ‘영상정보 및 계량값’ 화면에서 ‘대체전송입력’ 버튼을 하나로 확인하지 못했습니다. 확인된 버튼: {len(entry)}개.")
    state["step"] = "대체전송입력 열기"

    def notice_buttons():
        buttons = []
        for tab in portal_pages(context):
            notice = tab.get_by_text("전송장치에 장애(CCTV, 계량값 자동전송 오류 등)가 발생한 경우 사용 가능합니다.", exact=True)
            for text in notice.all():
                if not text.is_visible():
                    continue
                panel = text.locator("xpath=ancestor::*[.//button[normalize-space(.)='확인']][1]")
                confirm = panel.get_by_role("button", name="확인", exact=True)
                buttons.append(only(confirm, "대체전송 안내 확인"))
        return buttons

    confirmations = notice_buttons()
    if not confirmations:
        entry[0].click(timeout=5000)
        wait_for_portal_items(lambda: forms() or notice_buttons())
        confirmations = notice_buttons()
    if confirmations:
        if len(confirmations) != 1:
            raise ValueError("대체전송 안내창의 확인 버튼을 하나로 확인하지 못했습니다.")
        state["step"] = "대체전송 안내 확인"
        confirmations[0].click(timeout=5000, no_wait_after=True)

    open_forms = wait_for_portal_items(forms, timeout=15) if confirmations else forms()
    if not open_forms and confirmations:
        portal_inputs = [tab for tab in portal_pages(context) if POPUP.search(tab.url)]
        if portal_inputs:
            raise ValueError("올바로 입력창 주소는 열렸지만 대체전송 양식이 표시되지 않았습니다. PC 전용 Chrome의 입력창 화면을 확인해주세요.")
        raise ValueError("올바로 안내 확인 후 대체전송 입력창이 열리지 않았습니다.")
    if not open_forms:
        state["step"] = "공식 대체전송 입력창 직접 열기"
        direct_form = open_weighing_input(context, page)
        if direct_form is not None:
            return direct_form
    if len(open_forms) != 1:
        raise ValueError("올바로 ‘대체전송입력’을 눌렀지만 공식 입력창을 하나로 확인하지 못했습니다.")
    return open_forms[0]


def stopped_message(error, step):
    if isinstance(error, ValueError):
        return str(error)
    if type(error).__name__ == "TimeoutError":
        return f"‘{step}’ 단계에서 올바로 화면을 기다리다 시간이 초과됐습니다."
    if type(error).__name__ == "TargetClosedError":
        return f"‘{step}’ 단계에서 PC의 올바로 창 연결이 끊겼습니다."
    return f"‘{step}’ 단계에서 브라우저 동작을 완료하지 못했습니다."


def select_weighing_kind(page, state):
    state["step"] = "공인계량시설 계량정보 선택"
    change = page.get_by_text(re.compile(r"입력\s*구분을\s*변경\s*하시겠습니까"))
    gross_header = page.locator("th,td").filter(has_text=re.compile(r"^[\s*＊]*총\s*중\s*량[\s*＊]*$"))
    gross_inputs = page.locator("tr").filter(has=gross_header).locator(CONTROL)

    def form_ready():
        return any(item.is_visible() for item in gross_inputs.all())

    def kind_labels():
        expected = page.locator('label[for="subSendTypeClsW"]')
        labels = [item for item in expected.all() if item.is_visible()]
        if len(labels) == 1:
            return labels
        text = page.get_by_text(re.compile(r"^\s*공인\s*계량시설\s*계량\s*정보\s*$"))
        return [item for item in text.all() if item.is_visible()]

    if not change.is_visible() and not form_ready():
        choices = wait_for_portal_items(kind_labels, timeout=6)
        if len(choices) != 1:
            raise ValueError(f"공인계량시설 계량정보 선택 항목이 화면에서 {len(choices)}개 확인됐습니다.")
        choices[0].click()
        wait_for_portal_items(lambda: [True] if change.is_visible() or form_ready() else [], timeout=6)
    if change.is_visible():
        state["step"] = "입력 구분 변경 안내 확인"
        panel = change.locator("xpath=ancestor::*[.//button[normalize-space(.)='확인']][1]")
        button(panel, "확인").click()
    state["step"] = "총중량 입력칸 열림 확인"
    if not wait_for_portal_items(lambda: [True] if form_ready() else [], timeout=8):
        raise ValueError("공인계량시설 계량정보 양식이 열리지 않았습니다. 총중량 입력칸을 확인하지 못했습니다.")


def submit(context, fields, image, state):
    page = find_form(context, state)
    select_weighing_kind(page, state)
    state["step"] = "계량일시와 인수일자 입력"
    measured = row(page, "계량일시")
    measurement_date = only(measured.locator(CONTROL), "계량 날짜")
    received_date = only(row(page, "인수일자").locator(CONTROL), "인수일자")
    set_value(measurement_date, fields["date"])
    set_value(received_date, fields["received"])
    selects = [item for item in measured.locator("select").all() if item.is_visible()]
    if len(selects) != 2:
        raise ValueError("계량 시각 입력칸을 확인하지 못했습니다.")
    for control, value, label in zip(selects, fields["time"].split(":"), ("시", "분")):
        select_option(control, lambda code, name: any(
            item.isdigit() and int(item) == int(value) for item in (code, name)), label)

    def verify_dates():
        actual = measurement_date.input_value(), received_date.input_value()
        if actual != (fields["date"], fields["received"]):
            raise ValueError(f"올바로 날짜가 요청값과 다릅니다. 화면 계량일 {actual[0]}, 인수일 {actual[1]}.")

    state["step"] = "차량번호 선택"
    vehicle = fields["vehicle"]
    vehicle_field = row(page, "차량번호")
    vehicle_list = vehicle_field.locator("select")
    if vehicle_list.count() != 1:
        raise ValueError("차량번호 선택 목록을 하나로 확인하지 못했습니다.")

    def candidates():
        options = vehicle_list.locator("option").evaluate_all(
            "(items) => items.filter(item => item.value && !item.disabled).map(item => item.text.trim())")
        return [name for name in options if plate(name) == vehicle or
                (re.fullmatch(r"\d{4}", vehicle) and plate(name).endswith(vehicle))]

    matches = wait_for_portal_items(candidates, timeout=5)
    verify_dates()
    if len(matches) != 1:
        raise ValueError(f"계량일 {fields['date']}, 인수일 {fields['received']} 입력을 확인했습니다. "
                         f"차량번호 {vehicle}와 일치하는 목록 항목이 {len(matches)}개라 등록을 멈췄습니다.")
    def select_vehicle():
        verify_dates()
        return select_vehicle_in_form(page, vehicle_field, vehicle_list, matches[0])

    state["step"] = "총중량 입력"
    set_value(only(row(page, "총중량").locator(CONTROL), "총중량"), fields["gross"])
    state["step"] = "차량번호 드롭다운에서 선택"
    chosen = select_vehicle()
    state["step"] = "인계서 조회 및 선택"
    state["manifest_number"] = choose_manifest(page, fields, plate(chosen), state, select_vehicle)
    state["step"] = "계량증명서 첨부"
    png = image.startswith(b"\x89PNG")
    filename = "allbaro-" + state["id"][:12] + (".png" if png else ".jpg")
    payload = {"name": filename, "mimeType": "image/png" if png else "image/jpeg", "buffer": image}
    upload = page.locator('input[type="file"]:enabled')
    if upload.count() == 1:
        upload.set_input_files(payload)
    else:
        with page.expect_file_chooser(timeout=5000) as choice:
            button(page, "추가").click()
        choice.value.set_files(payload)
    page.get_by_text(filename, exact=True).wait_for(state="visible", timeout=8000)
    def verify_before_save():
        verify_dates()
        number = only(row(page, "인계서번호").locator(CONTROL), "인계서번호")
        if number.input_value().strip() != state["manifest_number"]:
            raise ValueError("저장 직전 인계서번호가 바뀌어 등록을 멈췄습니다.")
        native_vehicle = vehicle_list.evaluate(
            "(select) => select.selectedOptions[0]?.textContent || ''")
        shown_vehicle = vehicle_field.locator(
            ".select2-selection__rendered:visible, .select2-chosen:visible, "
            ".chosen-single > span:visible, .dropdown-toggle .filter-option-inner-inner:visible"
        ).all_text_contents()
        if not confirmed_vehicle(chosen, native_vehicle, shown_vehicle):
            raise ValueError("저장 직전 올바로 차량번호를 확인하지 못해 등록을 멈췄습니다.")
        gross = only(row(page, "총중량").locator(CONTROL), "총중량").input_value()
        if gross.replace(",", "").strip() != fields["gross"]:
            raise ValueError("총중량이 바뀌어 저장을 멈췄습니다.")
        shown_time = [item.locator("option:checked").text_content().strip() for item in selects]
        if any(not actual.isdigit() or int(actual) != int(expected)
               for actual, expected in zip(shown_time, fields["time"].split(":"))):
            raise ValueError("계량 시각이 바뀌어 저장을 멈췄습니다.")

    complete = page.get_by_text(
        re.compile(r"^\s*(정상적으로\s*)?(저장|등록|전송)(이)?\s*(되었습니다|완료되었습니다)\.?\s*$"))
    question = page.get_by_text(re.compile(r"^\s*저장\s*하시겠습니까\s*[?？]\s*$"))
    missing_vehicle = page.get_by_text(re.compile(r"^\s*차량번호를\s*입력해\s*주세요[.!]?\s*$"))

    def save_response():
        if any(item.is_visible() for item in complete.all()):
            return ["saved"]
        confirm = [item for item in question.all() if item.is_visible()]
        if confirm:
            return confirm
        if any(item.is_visible() for item in missing_vehicle.all()):
            return ["vehicle_required"]
        return []

    for attempt in range(2):
        verify_before_save()
        state["step"] = "저장 버튼 찾기"
        save = button(page, "저장")
        state["save_started"] = True
        save.click(timeout=5000, no_wait_after=True)
        response = wait_for_portal_items(save_response, timeout=10)
        if response != ["vehicle_required"]:
            break

        # Allbaro explicitly rejected the form before the confirmation step.
        state["save_started"] = False
        if attempt:
            raise ValueError("올바로 안내: 차량번호를 입력해 주세요. 차량을 다시 선택해도 저장이 거절됐습니다.")
        state["message"] = "올바로가 차량번호 입력을 요청했습니다. 같은 차량을 다시 선택하고 확인합니다."
        notice = only(missing_vehicle, "차량번호 입력 안내")
        panel = notice.locator(
            "xpath=ancestor::*[.//button[normalize-space(.)='확인'] or .//a[normalize-space(.)='확인']][1]")
        button(panel, "확인").click()
        notice.wait_for(state="hidden", timeout=5000)
        select_vehicle()
        manifest_field = only(row(page, "인계서번호").locator(CONTROL), "인계서번호")
        if not manifest_field.input_value().strip():
            state["message"] = "차량 재선택으로 비워진 인계서번호를 다시 조회합니다."
            choose_manifest(page, fields, plate(chosen), state, retry_vehicle=False,
                            expected_manifest=state["manifest_number"])
        if not page.get_by_text(filename, exact=True).is_visible():
            raise ValueError("차량 재선택 후 첨부 사진을 확인하지 못해 저장을 멈췄습니다.")
    if response != ["saved"]:
        if len(response) != 1:
            raise ValueError("올바로 저장확인 창을 하나로 확인하지 못했습니다.")
        panel = response[0].locator(
            "xpath=ancestor::*[.//button[normalize-space(.)='확인'] or .//a[normalize-space(.)='확인']][1]")
        state["step"] = "올바로 저장확인"
        button(panel, "확인").click(timeout=5000, no_wait_after=True)

    state["step"] = "올바로 저장 완료 확인"
    messages = wait_for_portal_items(
        lambda: [item for item in complete.all() if item.is_visible()], timeout=15
    )
    if not messages:
        raise ValueError("올바로 저장 완료 메시지를 확인하지 못했습니다.")
    state["step"] = "올바로 저장 완료 안내 닫기"
    try:
        message = messages[0]
        panel = message.locator(
            "xpath=ancestor::*[.//button[normalize-space(.)='닫기']][1]")
        button(panel, "닫기").click(timeout=5000, no_wait_after=True)
        if not page.is_closed():
            message.wait_for(state="hidden", timeout=5000)
    except Exception:
        if not page.is_closed():
            state["completion_notice_open"] = True



LOGIN_PATH = re.compile(r"/siren/cc/li/idxCcLiIgtSirenLgn\.do(?:[?#]|$)", re.I)


def signed_in(page):
    if not SITE.match(page.url) or LOGIN_PATH.search(page.url):
        return False
    logout = page.get_by_text("로그아웃", exact=True).or_(
        page.get_by_role("button", name="로그아웃", exact=True))
    return any(item.is_visible() for item in logout.all())


def login(context, credentials):
    for page in portal_pages(context):
        if signed_in(page):
            dismiss_home_notices(page)
            return False
    entry = next((page for page in context.pages if SITE.match(page.url) and LOGIN_PATH.search(page.url)), None)
    if entry is None:
        entry = context.new_page()
        entry.goto(LOGIN, wait_until="domcontentloaded", timeout=20000)
    if not SITE.match(entry.url) or not LOGIN_PATH.search(entry.url):
        raise ValueError("올바로 공식 로그인 화면을 확인하지 못했습니다.")
    account = only(entry.get_by_placeholder(re.compile(r"아이디|사용자\s*ID", re.I))
                   .or_(entry.get_by_label(re.compile(r"아이디|사용자\s*ID", re.I))), "아이디")
    password = only(entry.locator('input[type="password"]'), "비밀번호")
    action = password.evaluate("(element) => element.form?.action || ''")
    if action and not SITE.match(action):
        raise ValueError("올바로 공식 로그인 폼을 확인하지 못했습니다.")
    submit_button = button(entry, "로그인")
    try:
        account.fill(credentials["username"])
        password.fill(credentials["password"])
        submit_button.click()
        for _ in range(60):
            for page in portal_pages(context):
                if signed_in(page):
                    dismiss_home_notices(page)
                    return True
            entry.wait_for_timeout(250)
        raise ValueError("올바로 로그인 성공을 확인하지 못했습니다. 계정 정보나 추가 인증은 PC의 전용 Chrome에서 확인하세요.")
    finally:
        try:
            if SITE.match(entry.url) and LOGIN_PATH.search(entry.url) and password.is_visible():
                password.fill("")
        except Exception:
            pass


DETAIL_PATH = "/siren/cc/ee/idxCcEeIotEqpmnSttusMsrstndList.do"


def format_lookup_weight(raw):
    match = re.fullmatch(r"\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*(kg|t|톤)?\s*", raw, re.I)
    if not match:
        return ""
    weight = Decimal(match[1].replace(",", ""))
    if (match[2] or "t").lower() != "kg":
        weight *= 1000
    text = format(weight, ",f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text} kg"


def lookup_registered_records(context, fields, state):
    state["step"] = "등록 내역 조회 화면 열기"
    page = next((tab for tab in portal_pages(context)
                 if urlsplit(tab.url).path == DETAIL_PATH and signed_in(tab)), None)
    if page is None:
        source = next((tab for tab in portal_pages(context) if signed_in(tab)), None)
        if source is None:
            raise ValueError("올바로에 먼저 로그인하세요.")
        page = context.new_page()
        page.goto(urljoin(source.url, DETAIL_PATH), wait_until="domcontentloaded", timeout=15000)
    if not SITE.match(page.url) or urlsplit(page.url).path != DETAIL_PATH or not signed_in(page):
        raise ValueError("올바로 계근현황상세 화면을 열지 못했습니다. 로그인 상태를 확인하세요.")

    state["step"] = "등록 내역 화면의 날짜 입력칸 대기"
    start = page.get_by_role("textbox", name="측정날짜", exact=True).and_(page.locator("input:visible"))
    end = page.get_by_role("textbox", name="조회 종료일자", exact=True) .and_(page.locator("input:visible"))
    start.wait_for(state="visible", timeout=12000)
    end.wait_for(state="visible", timeout=12000)
    end_date = fields.get("end", fields["date"])
    state["step"] = "등록 내역 조회 날짜 입력"
    set_value(start, fields["date"])
    set_value(end, end_date)
    if (start.input_value(), end.input_value()) != (fields["date"], end_date):
        # Date widgets can adjust the opposite endpoint when a range becomes inverted.
        set_value(start, fields["date"])
        set_value(end, end_date)
    if (start.input_value(), end.input_value()) != (fields["date"], end_date):
        raise ValueError("올바로 조회 시작일과 종료일이 요청 날짜와 일치하지 않습니다.")
    pattern = re.compile(r"(\d{4}-\d{2}-\d{2})\s+((?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)")
    plate_pattern = re.compile(r"(?:[가-힣]{2})?\d{2,3}[가-힣]\d{4}")

    grid_rows = page.locator("tr:visible")

    def records():
        rows = grid_rows.evaluate_all(r"""rows => {
            const cellText = cell => (cell.innerText || cell.textContent || '').trim();
            const cells = row => Array.from(row.cells || []).filter(cell => cell.tagName === 'TD' || cell.tagName === 'TH');
            const normalize = text => text.replace(/\s/g, '');
            const midpoint = cell => { const r = cell.getBoundingClientRect(); return (r.left + r.right) / 2; };
            const columns = ['계근중량', '공차중량', '전송구분', '인계서번호'];
            const grids = new Map();
            const gridFor = row => row.closest('.GridMain') || row.closest('table');
            for (const row of rows) {
                const grid = gridFor(row);
                if (!grid) continue;
                const fields = cells(row);
                const headings = fields.map(cell => normalize(cellText(cell)));
                if (!headings.includes('차량번호') || !headings.includes('계근중량')) continue;
                if (!grids.has(grid)) grids.set(grid, new Map());
                const positions = grids.get(grid);
                for (const cell of fields) {
                    const label = normalize(cellText(cell));
                    if (!columns.includes(label) || !cell.getBoundingClientRect().width) continue;
                    if (!positions.has(label)) positions.set(label, new Set());
                    positions.get(label).add(Math.round(midpoint(cell)));
                }
            }
            const measuredAt = /^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?$/;
            return rows.flatMap(row => {
                const fields = cells(row);
                const values = fields.map(cellText);
                if (!values.some(value => measuredAt.test(value))) return [];
                const positions = grids.get(gridFor(row));
                const details = {};
                const manifests = [];
                if (positions) for (const [label, xs] of positions) {
                    if (label !== "인계서번호" && xs.size !== 1) continue;
                    for (const x of xs) {
                    const field = fields.find(cell => {
                        const r = cell.getBoundingClientRect();
                        return r.left <= x && x < r.right;
                    });
                    if (field && label === "인계서번호") manifests.push(cellText(field));
                    else if (field) details[label] = cellText(field);
                    }
                }
                return [{values, details, manifests}];
            });
        }""")
        result = []
        for row_data in rows:
            cells = row_data["values"]
            measured = next((match.groups() for cell in cells if (match := pattern.fullmatch(cell))), None)
            vehicle = next((plate(cell) for cell in cells if plate_pattern.fullmatch(plate(cell))), "")
            if not measured or not fields["date"] <= measured[0] <= end_date or not vehicle:
                continue
            details = row_data["details"]
            entry = {"vehicle": vehicle, "time": measured[1], "date": measured[0]}
            for label in ("계근중량", "공차중량"):
                value = format_lookup_weight(details.get(label, ""))
                if value:
                    entry[label] = value
            ids = list(dict.fromkeys(value for value in row_data["manifests"] if re.fullmatch(r"\d{8,15}", value)))
            if len(ids) == 1:
                entry["인계서번호"] = ids[0]
            if details.get("전송구분") in ("자동", "대체", "예외"):
                entry["전송구분"] = details["전송구분"]
            result.append(entry)
        return result

    previous = records()
    responses = []

    def on_response(response):
        parsed = urlsplit(response.url)
        if (parsed.scheme == "https" and parsed.hostname in ("allbaro.or.kr", "www.allbaro.or.kr")
                and response.request.resource_type in ("xhr", "fetch", "document") and response.ok):
            responses.append(response)

    page.on("response", on_response)
    try:
        empty = page.get_by_text(re.compile(
            r"^\s*(조회된 (데이터|자료|내역)가 없습니다|조회 결과가 없습니다|총\s*0\s*건)\.?\s*$"))
        for attempt in range(2):
            responses.clear()
            state["step"] = "등록 내역 조회 버튼 누르기"
            button(page, "조회").click(timeout=12000, no_wait_after=True)
            state["step"] = "선택한 날짜의 조회 결과 확인"
            deadline = time.monotonic() + 18
            empty_since = None
            while time.monotonic() < deadline:
                if LOGIN_PATH.search(page.url):
                    raise ValueError("올바로 로그인 세션이 만료됐습니다. 도우미에서 다시 로그인해주세요.")
                if (start.input_value(), end.input_value()) == (fields["date"], end_date):
                    current = records()
                    if current and (current != previous or responses):
                        state["records"] = current
                        return
                    if not current and any(item.is_visible() for item in empty.all()):
                        now = time.monotonic()
                        if empty_since is None:
                            empty_since = now
                        if now - empty_since >= 3:
                            if attempt == 0:
                                break
                            if responses or previous:
                                state["records"] = []
                                return
                    else:
                        empty_since = None
                else:
                    empty_since = None
                page.wait_for_timeout(250)
            else:
                break
        raise ValueError("올바로에서 선택한 날짜의 결과를 확인하지 못했습니다. 계근현황상세 화면의 조회 결과를 확인해주세요.")
    finally:
        page.remove_listener("response", on_response)


def lookup_pending_records(context, fields, state):
    if any(POPUP.search(tab.url) for tab in portal_pages(context)):
        raise ValueError("미등록 조회를 시작하려면 PC에 열려 있는 대체전송 입력창을 닫아주세요.")
    lookup_registered_records(context, fields, state)
    registered = state.pop("records")
    first = datetime.date.fromisoformat(fields["date"])
    last = datetime.date.fromisoformat(fields["end"])
    total = (last - first).days + 1
    state["days"] = []
    for offset in range(total):
        date = (first + datetime.timedelta(days=offset)).isoformat()
        state["message"] = f"{date} 차량번호를 확인하고 있습니다. ({offset + 1}/{total}일)"
        day = {"date": date, "vehicles": []}
        page = None
        try:
            page = find_form(context, state)
            select_weighing_kind(page, state)
            set_value(only(row(page, "계량일시").locator(CONTROL), "계량 날짜"), date)
            set_value(only(row(page, "인수일자").locator(CONTROL), "인수일자"), date)
            page.wait_for_timeout(500)
            vehicles = row(page, "차량번호").locator("select")
            if vehicles.count() != 1:
                raise ValueError("차량번호 선택 목록을 확인하지 못했습니다.")
            plate_pattern = re.compile(r"(?:[가-힣]{2})?\d{2,3}[가-힣]\d{4}")
            deadline = time.monotonic() + 5
            current = []
            while time.monotonic() < deadline:
                options = vehicles.locator("option").evaluate_all(
                    "(options) => options.filter(item => !item.disabled).map(item => item.text.trim())")
                current = list(dict.fromkeys(text for text in options if plate_pattern.fullmatch(plate(text))))
                if current:
                    break
                page.wait_for_timeout(250)
            if not current:
                raise ValueError("차량번호 목록에 표시되는 차량을 확인하지 못했습니다.")
            existing = [entry["vehicle"] for entry in registered if entry["date"] == date]
            pending = [value for value in current
                       if not any(same_manifest_vehicle(value, saved) for saved in existing)]
            for index, value in enumerate(pending):
                try:
                    if index:
                        if page is not None and not page.is_closed():
                            page.close()
                        page = find_form(context, state)
                        select_weighing_kind(page, state)
                        set_value(only(row(page, "계량일시").locator(CONTROL), "계량 날짜"), date)
                        set_value(only(row(page, "인수일자").locator(CONTROL), "인수일자"), date)
                    received = only(row(page, "인수일자").locator(CONTROL), "인수일자")
                    vehicle_list = row(page, "차량번호").locator("select")
                    wait_for_portal_items(lambda: vehicle_list.locator("option").evaluate_all(
                        "(items, name) => items.filter(item => item.value && !item.disabled && item.text.trim() === name).map(item => item.value)",
                        value), timeout=5)
                    def select_pending_vehicle():
                        return select_vehicle_in_form(page, row(page, "차량번호"), vehicle_list, value)

                    select_pending_vehicle()
                    _, _, records = read_manifest_records(page, state, select_pending_vehicle, allow_empty=True)
                    if received.input_value() != date:
                        raise ValueError("올바로 인수일자가 변경되었습니다.")
                    if matching_rows(records, date, plate(value)):
                        day["vehicles"].append({"vehicle": value})
                except Exception:
                    day["error"] = "일부 차량의 인계서 조회 결과를 확인하지 못했습니다."
        except Exception:
            day["error"] = "올바로 차량번호 목록을 확인하지 못했습니다."
        finally:
            if page is not None and not page.is_closed():
                page.close()
        state["days"] = [*state["days"], day]


class Registration:
    def __init__(self):
        self.last_used = time.monotonic()
        self.signed_in = False
        self.stop = threading.Event()
        self.pending = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.state = None
        self.ready = False
        self.error = ""
        self.submitted = set()

    def enqueue(self, fields, image):
        with self.lock:
            if not self.signed_in:
                raise ValueError("올바로에 먼저 로그인하세요.")
            if not self.ready:
                raise ValueError(self.error or "PC의 올바로 연결 브라우저가 아직 준비되지 않았습니다.")
            if self.state and self.state["status"] in ("queued", "running"):
                raise ValueError("앞선 등록 요청을 처리 중입니다.")
            digest = hashlib.sha256(image).digest()
            if digest in self.submitted:
                raise ValueError("이 사진은 이미 저장을 시도했습니다. 올바로 목록에서 먼저 확인하세요.")
            self.state = {"id": secrets.token_hex(12), "status": "queued", "message": "등록 요청을 받았습니다.",
                          "save_started": False}
            self.pending.put_nowait(("register", self.state, fields, image, digest))
            return dict(self.state)

    def enqueue_lookup(self, fields):
        with self.lock:
            if not self.signed_in or not self.ready:
                raise ValueError("올바로에 먼저 로그인하세요.")
            if self.state and self.state["status"] in ("queued", "running"):
                raise ValueError("앞선 요청을 처리 중입니다.")
            self.state = {"id": secrets.token_hex(12), "status": "queued",
                          "message": "등록 내역 조회를 요청했습니다.", "save_started": False}
            self.pending.put_nowait(("lookup", self.state, fields, None, None))
            return dict(self.state)

    def enqueue_login(self, username, password, starting=False, remember=None):
        with self.lock:
            if not self.ready and not starting:
                raise ValueError(self.error or "PC의 전용 Chrome이 아직 준비되지 않았습니다.")
            if self.state and self.state["status"] in ("queued", "running"):
                raise ValueError("앞선 요청을 처리 중입니다.")
            self.state = {"id": secrets.token_hex(12), "status": "queued", "message": "올바로 로그인을 요청했습니다.",
                          "save_started": False}
            self.pending.put_nowait(("login", self.state, {"username": username, "password": password}, remember, None))
            return dict(self.state)

    def snapshot(self, identifier):
        with self.lock:
            return dict(self.state) if self.state and self.state["id"] == identifier else None

    def run_jobs(self, context):
        next_check = 0
        while not self.stop.is_set() and context.pages:
            if time.monotonic() - self.last_used > 1800:
                self.stop.set()
                break
            try:
                kind, state, fields, image, digest = self.pending.get(timeout=0.35)
            except queue.Empty:
                context.cookies()
                now = time.monotonic()
                if self.signed_in and now >= next_check:
                    next_check = now + 5
                    portal = [page for page in context.pages if SITE.match(page.url)]
                    if not portal or (all(LOGIN_PATH.search(page.url) for page in portal)
                                      and not any(signed_in(page) for page in portal)):
                        with self.lock:
                            self.signed_in = False
                continue
            with self.lock:
                state.update(status="running", message="올바로 로그인 중입니다." if kind == "login" else "올바로에서 입력과 첨부를 진행 중입니다.")
            try:
                if kind == "login":
                    authenticated = login(context, fields)
                    outcome = ("signed_in", "올바로 로그인 상태를 확인했습니다.")
                    if image is not None and not authenticated:
                        outcome = ("signed_in", "로그인 정보는 새 로그인에 성공했을 때 저장됩니다. 기존 세션이 만료되면 다시 로그인하세요.")
                    if image is not None and authenticated:
                        try:
                            image(fields)
                            outcome = ("signed_in", "올바로 로그인과 PC 저장을 확인했습니다.")
                        except Exception:
                            outcome = ("signed_in", "올바로 로그인은 됐지만 PC에 로그인 정보를 저장하지 못했습니다.")
                elif kind == "lookup":
                    if fields.get("pending"):
                        lookup_pending_records(context, fields, state)
                        outcome = ("pending_listed", "날짜별 미등록 조회를 마쳤습니다.")
                    else:
                        lookup_registered_records(context, fields, state)
                        outcome = ("listed", f"올바로 등록 내역 {len(state['records'])}건을 확인했습니다.")
                else:
                    submit(context, fields, image, state)
                    outcome = ("saved", "올바로 저장 완료를 확인했습니다. 안내창이 남아 있으면 닫아주세요."
                               if state.get("completion_notice_open") else "올바로 저장 완료를 확인했습니다.")
            except Exception as error:
                if state["save_started"]:
                    outcome = ("check", "저장 클릭 후 완료를 확인하지 못했습니다. 중복 등록을 막기 위해 PC의 올바로 목록에서 확인하세요.")
                else:
                    note = stopped_message(error, state.get("step", "올바로 로그인"))
                    outcome = ("stopped", note)
            with self.lock:
                if kind == "login":
                    self.signed_in = outcome[0] == "signed_in"
                if state["save_started"]:
                    self.submitted.add(digest)
                state.update(status=outcome[0], message=outcome[1])
            if kind == "login":
                fields.clear()
            del fields, image

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.stop.set()
            self.error = "PC에서 Python Playwright를 설치한 뒤 등록 서버를 다시 시작하세요."
            print(self.error, flush=True)
            return

        profile = tempfile.TemporaryDirectory(prefix="allbaro-session-")
        directory = profile.name
        try:
            # Keep Chrome password prompts off in this temporary automation profile.
            preferences = Path(directory) / "Default" / "Preferences"
            preferences.parent.mkdir()
            preferences.write_text(json.dumps({
                "credentials_enable_service": False,
                "profile": {"password_manager_enabled": False},
            }), encoding="utf-8")
            with sync_playwright() as browser:
                for attempt in range(3):
                    if self.stop.is_set():
                        return
                    context = None
                    try:
                        self.signed_in = False
                        context = browser.chromium.launch_persistent_context(
                            str(directory), channel="chrome", headless=False)
                        context.set_default_timeout(6000)
                        page = context.pages[0] if context.pages else context.new_page()
                        try:
                            page.goto(LOGIN, wait_until="domcontentloaded", timeout=30000)
                        except Exception as error:
                            print(f"올바로 시작 페이지 확인: {type(error).__name__}", flush=True)
                        if context.pages and not self.stop.is_set():
                            self.error = ""
                            self.ready = True
                            self.run_jobs(context)
                    except Exception as error:
                        if not self.stop.is_set():
                            detail = str(error).splitlines()
                            print(f"Chrome 연결 오류: {type(error).__name__}: {detail[0] if detail else '세부 메시지 없음'}", flush=True)
                    finally:
                        with self.lock:
                            self.ready = False
                            try:
                                kind, state, fields, _, _ = self.pending.get_nowait()
                            except queue.Empty:
                                pass
                            else:
                                if kind == "login":
                                    fields.clear()
                                state.update(status="stopped", message="Chrome 연결이 종료되었습니다. 다시 연결된 뒤 요청하세요.")
                        if context is not None:
                            try:
                                context.close()
                            except Exception:
                                pass
                    if self.stop.is_set():
                        return
                    if attempt < 2:
                        self.error = "PC의 전용 Chrome에 다시 연결하고 있습니다."
                        print(self.error, flush=True)
                        if self.stop.wait(5):
                            return
                self.error = "PC의 전용 Chrome 연결에 실패했습니다. 전용 Chrome 창을 확인하세요."
        except Exception as error:
            self.error = f"Chrome 연결을 준비하지 못했습니다 ({type(error).__name__})."
        finally:
            self.stop.set()
            self.signed_in = False
            try:
                profile.cleanup()
            except OSError:
                pass
            if self.error and not self.stop.is_set():
                print(self.error, flush=True)
