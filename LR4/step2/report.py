"""Build just subsection 2.2 from recorded observations (no screenshot placeholders)."""

from statistics import median

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import PUBLIC, SIZES, VOTERS


def fmt(v, n=0):
    return f"{v:,.{n}f}".replace(",", " ").replace(".", ",")


def write(path, groups, gas, info, stats):
    d = Document()
    d.core_properties.author = "Пивовар С. Є."
    d.core_properties.title = "Лабораторна робота №4. Продуктивність блокчейн-частини"
    d.core_properties.comments = ""
    s = d.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin, s.right_margin = Cm(3), Cm(1.5)
    s.top_margin = s.bottom_margin = Cm(2)
    for name in ("Normal", "Heading 2", "Heading 3"):
        style = d.styles[name]
        style.font.name = "Times New Roman"
        style.font.size = Pt(14)
        style.font.bold = False
        style.font.color.rgb = RGBColor(0, 0, 0)
        fonts = style.element.rPr.rFonts
        for attr in list(fonts.attrib):
            if "theme" in attr.lower():
                del fonts.attrib[attr]
        f = style.paragraph_format
        f.space_before = f.space_after = Pt(0)
        f.line_spacing = 1.5
        f.first_line_indent = Cm(1.25)
        f.alignment = Align.JUSTIFY

    def par(text, heading=0, new=False, caption=False):
        p = d.add_paragraph(text, style=f"Heading {heading}" if heading else "Normal")
        f = p.paragraph_format
        f.page_break_before = new
        if heading or caption:
            f.keep_with_next = True
            f.space_before = Pt(4)
            f.space_after = Pt(3)
            f.line_spacing = 1.2
            p.alignment = Align.LEFT
        if caption:
            p.runs[0].font.size = Pt(13)
            f.first_line_indent = Pt(0)
        return p

    def table(title, columns, rows, widths):
        par(title, caption=True)
        t = d.add_table(rows=0, cols=len(columns))
        t.autofit = False
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for col, width in zip(t.columns, widths):
            col.width = Cm(width)
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            e = OxmlElement("w:" + edge)
            for k, v in (("val", "single"), ("sz", "5"), ("color", "657079")):
                e.set(qn("w:" + k), v)
            borders.append(e)
        t._tbl.tblPr.append(borders)
        for i, row in enumerate([columns, *rows]):
            r = t.add_row()
            r._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for c, v, width in zip(r.cells, row, widths):
                c.width = Cm(width)
                c.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                p = c.paragraphs[0]
                p.alignment = Align.CENTER
                f = p.paragraph_format
                f.first_line_indent = Cm(0)
                f.space_before = f.space_after = Pt(2)
                f.line_spacing = 1
                p.add_run(str(v)).font.size = Pt(12)
                if not i:
                    fill = OxmlElement("w:shd")
                    fill.set(qn("w:fill"), "EBF0F3")
                    c._tc.get_or_add_tcPr().append(fill)

    def figure(name, caption):
        p = d.add_paragraph()
        p.alignment = Align.CENTER
        f = p.paragraph_format
        f.first_line_indent = Pt(0)
        f.space_before = Pt(5)
        f.line_spacing = 1
        f.keep_with_next = True
        p.add_run().add_picture(str(PUBLIC / name), width=Cm(15.0))
        p = par(caption, caption=True)
        p.alignment = Align.CENTER
        p.paragraph_format.keep_with_next = False

    full = "Sepolia" in groups
    par("2.2 Крок 2. Продуктивність блокчейн-частини", 2)
    par("2.2.1 Затримка підтвердження операцій (E01)", 3)
    par(
        "За NFR-04 медіана часу кожної операції має бути в межах 2 с в Anvil і 30 с у Sepolia. У сценарії ЛР 2 три виборці віддали 400 DGT «за» і 600 DGT «проти». Дві тестові позначки зменшили вагу «проти» до 150 DGT. Кожна виплата Alice становила 0,0001 тестового ETH."
    )
    par(
        "Монотонний таймер вимірював час від надсилання підписаної транзакції до першої успішної квитанції без очікування фаз. Квитанцію запитували одразу й далі щосекунди. Для commitVote та revealVote врахували лише голос Alice."
    )
    maxmed = {}
    passed = {}
    for index, (net, by_method) in enumerate(groups.items()):
        data = info[net]
        if index:
            par("Результати в мережі Sepolia", 3, new=True)
            ids = [r["id"] for r in data["rounds"] if r["status"] == "done"]
            skipped = [r["id"] for r in data["rounds"] if r["status"] != "done"]
            note = (
                (
                    " Поза вибіркою залишилися спроби № "
                    + ", ".join(map(str, skipped))
                    + ". Їхні квитанції збережено в журналі."
                )
                if skipped
                else ""
            )
            par(
                "У Sepolia (chain ID 11155111) використали контракти ЛР 2. До вибірки увійшли повні серії для пропозицій № "
                + ", ".join(map(str, ids))
                + "."
                + note
            )
        factor, unit, digits = (1, "с", 3) if index else (1000, "мс", 3)
        values = {m: stats([v * factor for v in a]) for m, a in by_method.items()}
        rows = [
            [m, r["n"], *[fmt(r[k], digits) for k in ("minimum", "q1", "median", "q3", "maximum")]]
            for m, r in values.items()
        ]
        table(
            f"Таблиця {4 + index} – Час підтвердження в {net}, {unit}",
            ["Операція", "n", "Мін.", "Q1", "Медіана", "Q3", "Макс."],
            rows,
            [3.1, 1.0, 2.3, 2.3, 2.5, 2.3, 2.7],
        )
        figure(f"E01_{net}.png", f"Рисунок 2.{index + 1} – Розподіл часу підтвердження в {net}")
        slow = max(values, key=lambda m: values[m]["median"])
        maxmed[net] = values[slow]["median"]
        limit = 30 if index else 2000
        failed = [m for m in values if values[m]["median"] > limit]
        passed[net] = not failed
        result = (
            "Ліміт перевищили " + ", ".join(failed) + "."
            if failed
            else f"Усі п’ять медіан у межах {fmt(limit)} {unit}."
        )
        largest = max(values, key=lambda m: values[m]["maximum"] - values[m]["minimum"])
        r = values[largest]
        par(
            f"Найбільшу медіану мав виклик {slow} – {fmt(maxmed[net], digits)} {unit}. {result} Найбільший розкид спостерігали для {largest} – від {fmt(r['minimum'], digits)} до {fmt(r['maximum'], digits)} {unit}."
        )
        if not index:
            par(
                "Anvil одразу створює блок. На графіку видно кожен вимір, а межі прямокутників відповідають квартилям Q1 і Q3."
            )
        else:
            worst = max(values, key=lambda m: values[m]["q3"] - values[m]["q1"])
            widest = values[worst]["q3"] - values[worst]["q1"]
            delta = maxmed[net] - maxmed["Anvil"] / 1000
            par(
                f"Найбільший міжквартильний розмах у {worst} становив {fmt(widest, 3)} с. Різниця між найбільшими медіанами Sepolia та Anvil дорівнює {fmt(delta, 3)} с. На затримку впливають час включення до блока й момент опитування RPC. П’яти вимірів замало для оцінки рідкісних затримок."
            )
        if data["errors"] or data["excluded"]:
            par(
                f"Помилок і переривань – {data['errors']}. Вимірів п’яти операцій поза повними серіями – {data['excluded']}."
            )
        else:
            par(
                f"У мережі {net} отримано {sum(map(len, by_method.values()))} вимірів без помилок і тайм-аутів."
            )
    par("2.2.2 Залежність витрат газу від розміру пакета (E02)", 3, new=True)
    par(
        "В Anvil перевірили, чи розмір пакета впливає на газ сильніше за кількість голосів. Кожен пакет подали зі стану після розкриття голосів, з окремим хешем і кількістю позначок. Для дев’яти комбінацій по п’ять разів зчитали gasUsed з квитанцій submitMarks і finalize."
    )
    med = lambda n, k: median(gas["submitMarks", n, k])
    rows = [
        [k, *[fmt(med(n, k)) for n in VOTERS], fmt(max(max(gas["finalize", n, k]) for n in VOTERS))]
        for k in SIZES
    ]
    number = 5 + int(full)
    table(
        f"Таблиця {number} – Медіани submitMarks та максимуми finalize, gas",
        ["Позначок", "32 голоси", "52 голоси", "102 голоси", "finalize"],
        rows,
        [2.7, 3.4, 3.4, 3.4, 3.3],
    )
    figure("E02_gas.png", f"Рисунок 2.{number - 3} – Витрати газу на перший пакет позначок")
    span = lambda x: max(x) - min(x)
    between = max(span([med(n, k) for n in VOTERS]) for k in SIZES)
    within = min(span([med(n, k) for k in SIZES]) for n in VOTERS)
    slopes = [(med(32, b) - med(32, a)) / (b - a) for a, b in [(1, 10), (10, 30)]]
    stable = all(len(set(v)) == 1 for v in gas.values())
    par(
        (
            "У кожній комбінації всі п’ять результатів збіглися. "
            if stable
            else "Розкид наведено у statistics.csv. "
        )
        + f"Розмах медіан за кількістю голосів становив {fmt(between)} gas, за розміром пакета – {fmt(within)} gas. За 32 голосів одна додаткова позначка коштувала в середньому {fmt(slopes[0], 1)} gas на інтервалі 1–10 і {fmt(slopes[1], 1)} gas на інтервалі 10–30."
    )
    growth = (
        "Витрати зростають майже лінійно."
        if min(slopes) > 0 and max(slopes) / min(slopes) < 1.05
        else "Приріст на двох інтервалах відрізняється."
    )
    par(
        growth
        + " DAO читає бюлетень за адресою та записує позначку в SybilRegistry без обходу всіх голосів. Лише найбільший пакет дав більшість (400 проти 240 DGT), тож finalize додатково зберіг час дозволеного виконання."
    )
    batch = max(max(gas["submitMarks", n, 30]) for n in VOTERS)
    final = max(max(v) for (m, n, k), v in gas.items() if m == "finalize")
    verdict = "виконано" if batch <= 3_000_000 and final <= 200_000 else "не виконано"
    par("Проміжний висновок", 3)
    nfr4 = (
        (
            "NFR-04 "
            + ("виконано" if all(passed.values()) else "не виконано")
            + f" з максимальними медіанами {fmt(maxmed['Anvil'], 3)} мс в Anvil і {fmt(maxmed['Sepolia'], 3)} с у Sepolia."
        )
        if full
        else "NFR-04 перевірено локально. Бракує 25 вимірів у Sepolia."
    )
    par(
        f"NFR-05 {verdict}. Для 30 позначок максимум становив {fmt(batch)} із 3 000 000 gas, для finalize – {fmt(final)} із 200 000 gas. {nfr4}"
    )
    d.save(path)
