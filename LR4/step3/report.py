"""Build just subsection 2.3 from recorded observations (no screenshot placeholders)."""

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import OUTPUT as PUBLIC
from .load import LEVELS


def fmt(v, n=0):
    return f"{v:,.{n}f}".replace(",", " ").replace(".", ",")


def write(path, waves, runs, env):
    d = Document()
    d.core_properties.author = "Пивовар С. Є."
    d.core_properties.title = "Лабораторна робота №4. Навантаження"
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
                f.space_before = f.space_after = Pt(1.5)
                f.line_spacing = 1
                p.add_run(str(v)).font.size = Pt(11)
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
        p.add_run().add_picture(str(PUBLIC / name), width=Cm(15.3))
        p = par(caption, caption=True)
        p.alignment = Align.CENTER
        p.paragraph_format.keep_with_next = False

    def group(mode, n=200):
        return waves[(waves.condition == mode) & (waves.clients == n)]

    def mid(mode, col, n=200):
        return group(mode, n)[col].median()

    def interval(series, places=1):
        return fmt(series.min(), places) + "–" + fmt(series.max(), places)

    def rate(mode):
        return fmt(mid(mode, "rate"), 2)

    def p95(mode, n=200):
        return fmt(mid(mode, "p95_ms", n), 1)

    par("2.3 Крок 3. Навантаження", 2)
    par("2.3.1 Одночасне читання та запис голосів (E03)", 3)
    par(
        f"На локальному стенді ({env[0]['os'].split('-')[0]}, Python {env[0]['python']}, Anvil) виконали 40 хвиль по 10, 50, 100 і 200 клієнтів. За спільним сигналом кожен клієнт один раз читав /api/decisions/1 або надсилав commitVote. Перед хвилею запису створювали пропозицію та підписували транзакції з різних гаманців."
    )
    par(
        "Кількість успішних дій ділили на час усієї хвилі з тайм-аутами. Для p50 і p95 брали лише успішні дії. У таблиці наведено медіани п’яти хвиль і загальну частку помилок."
    )
    values = []
    for mode, action in [("read", "Читання"), ("write", "Запис")]:
        for n in LEVELS:
            s = group(mode, n)
            values.append(
                [
                    action,
                    n,
                    f"{s.success.sum()} / {5 * n}",
                    fmt(s.errors_pct.mean(), 1),
                    fmt(s.rate.median(), 2),
                    fmt(s.p50_ms.median(), 1),
                    p95(mode, n),
                ]
            )
    table(
        "Таблиця 7 – Результати 3 600 спроб у двох серіях",
        ["Дія", "Клієнтів", "Успішно", "Помилки, %", "Опер./с", "p50, мс", "p95, мс"],
        values,
        [2.2, 1.9, 2.5, 2.6, 2.1, 2.5, 2.7],
    )
    figure(
        "E03_load.png", "Рисунок 2.4 – Пропускна здатність і затримка за п’ять хвиль"
    )
    bigger = [mid(m, "p95_ms") > mid(m, "p95_ms", 10) for m in ("read", "write")]
    verdict = (
        "в обох серіях"
        if all(bigger)
        else "лише для читання"
        if bigger[0]
        else "лише для запису"
        if bigger[1]
        else "для жодної дії"
    )
    par(
        f"Точки показують окремі хвилі, лінії – медіани. Зі збільшенням навантаження з 10 до 200 клієнтів медіана p95 зросла {verdict}."
        if any(bigger)
        else "Лінії з’єднують медіани п’яти хвиль. За 200 клієнтів медіана p95 не перевищила значення для 10 клієнтів у жодній серії."
    )

    par("2.3.2 Визначення вузького місця", 3, new=True)
    loss = int(group("read").failed.sum())
    queue = mid("read", "queue_ms")
    web = mid("read", "web3_ms")
    sql = mid("read", "sql_ms")
    par(
        f"За 200 клієнтів кількість невдалих запитів становила {loss} із 1 000 (тайм-аут сокета – 30 с). Від надсилання до входу в обробник минало {fmt(queue, 1)} мс, три виклики Web3 займали {fmt(web, 1)} мс, читання SQLite – {fmt(sql, 1)} мс. Це медіани середніх значень для успішних запитів у кожній хвилі. Перший інтервал охоплює встановлення з’єднання, чергу та запуск потоку."
    )
    par(
        f"Щоб відокремити причини затримки, збільшили розмір черги з’єднань HTTP із {env[0]['api_backlog']} до 256. Потім за тієї ж черги замінили три звернення до контрактів збереженими відповідями для пропозиції №1. Кожну відповідь API порівняли з еталоном побайтово."
    )
    diag = []
    for mode, label in [
        ("read", "Штатний API"),
        ("backlog", "Черга 256"),
        ("cache", "Черга 256 і кеш"),
        ("write", "Запис і квитанція"),
        ("lookup", "Два читання RPC"),
    ]:
        g = group(mode)
        diag.append(
            [
                label,
                f"{g.success.sum()} / 1000",
                rate(mode),
                p95(mode),
                interval(g.p95_ms),
            ]
        )
    table(
        "Таблиця 8 – Контрольні вимірювання за 200 клієнтів",
        ["Умова", "Успішно", "Опер./с", "p95, мс", "Мін.–макс. p95, мс"],
        diag,
        [4.1, 2.5, 2.1, 3.0, 4.8],
    )
    qgain = mid("backlog", "rate") / mid("read", "rate")
    cgain = mid("cache", "rate") / mid("backlog", "rate")
    if qgain > 1 and group("backlog").failed.sum() <= loss:
        readfinding = f"Збільшення черги підвищило пропускну здатність у {fmt(qgain, 2)} раза. Це вказує на обмеження під час приймання з’єднань."
        bottleneck = "Читання обмежувала черга HTTP-з’єднань."
    else:
        readfinding = (
            "Зміна черги не дала однозначного виграшу за швидкістю та надійністю."
        )
        bottleneck = "Розмір черги сам по собі не пояснює затримку читання."
    if cgain > 1:
        readfinding += f" Кешування додатково збільшило швидкість у {fmt(cgain, 2)} раза. Для завершеної пропозиції доцільно повторно використовувати перевірений результат із прив’язкою до версії моделі та хешу звіту."
    else:
        readfinding += " Додаткового приросту від кешування не виявлено."
    par(readfinding)
    par(
        f"Для commitVote надсилання до отримання хешу займало {fmt(mid('write', 'submit_ms'), 1)} мс, очікування квитанції – {fmt(mid('write', 'receipt_ms'), 1)} мс. Контрольна пара запитів до Anvil читала вже записану транзакцію та її квитанцію. Різниця у швидкості ({rate('lookup')} проти {rate('write')} опер./с) враховує також обробку підпису й створення блока."
    )
    par(
        "Перевірена межа – 200 одночасних клієнтів. Короткі хвилі не визначають сталої пропускної здатності під безперервним навантаженням."
    )

    par("2.3.3 Повний сценарій голосування (E04)", 3, new=True)
    par(
        "У п’яти мережах Anvil виміряли час від створення пропозиції №2 у Chromium до квитанції claim. У кожній мережі голосували 32 учасники."
    )
    par(
        "Після 10 позначок результат змінився з 464 проти 536 на 452 проти 428 DGT. Щоразу отримано одну виплату 0,01 ETH, залишок до виплати – 0."
    )
    items = [
        ("wall", "Повний час"),
        ("technical_s", "Технічний час"),
        ("ui_api", "Інтерфейс і тест"),
        ("poll", "Очікування опитування"),
        ("all_rpc", "Усі виклики RPC"),
        ("oracle", "Інші дії оракула"),
        ("ml", "Рішення ML"),
        ("storage", "Сховище оракула"),
        ("advance", "Зміна фаз Anvil"),
    ]
    table(
        "Таблиця 9 – Тривалість сценарію та його складових, с",
        ["Показник", "Мін.", "Q1", "Медіана", "Q3", "Макс."],
        [
            [label, *[fmt(v, 3) for v in runs[k].quantile([0, 0.25, 0.5, 0.75, 1])]]
            for k, label in items
        ],
        [5.7, 2.05, 2.05, 2.6, 2.05, 2.05],
    )
    par(
        f"Anvil пропускав {interval(runs.jump_s, 0) if runs.jump_s.nunique() > 1 else fmt(runs.jump_s.iloc[0])} с без реального очікування фаз. Із технічного часу вилучено обробку трьох команд переходу."
    )
    figure("E04_scenario.png", "Рисунок 2.5 – Розподіл часу між складовими сценарію")
    share = (runs.ui_api / runs.wall * 100).median()
    par(
        f"Медіанна частка часу інтерфейсу й Playwright – {fmt(share, 1)} %. Рішення ML займало {fmt(runs.ml.median() * 1000, 1)} мс за медіаною. Вкладені інтервали враховано один раз."
    )
    par("Проміжний висновок", 3)
    par(
        f"{bottleneck} Пропозицію №2 виконано 5 разів із 5 за медіанного часу {fmt(runs.wall.median(), 3)} с."
    )
    d.save(path)
