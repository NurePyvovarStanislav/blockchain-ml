from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import OUT as PUBLIC


def fmt(v, n=0):
    return f"{v:,.{n}f}".replace(",", " ").replace(".", ",")


def write(path, runs, pairs, waves, env, errors):
    d = Document()
    d.core_properties.author = "Станіслав Пивовар"
    d.core_properties.title = "Лабораторна робота №4. Порівняння з централізованим рішенням"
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

    def med(system, col):
        return runs.loc[runs.system == system, col].median()

    def signed(v):
        return ("+" if v > 0 else "−" if v < 0 else "") + fmt(abs(v), 3)

    a, s = pairs.anvil_s.median(), pairs.sqlite_s.median()
    delta = pairs.delta_s.median()
    wins = int((pairs.delta_s > 0).sum())
    os_name = env["os"].split("-")[0]
    par("2.5 Крок 5. Порівняння з централізованим рішенням", 2)
    par("2.5.1 Повний цикл голосування (E10)", 3)
    par(
        f"Перевірили, чи сервер із SQLite швидше завершує голосування. На одному стенді ({os_name}, Python {env['python']}) виконали п’ять пар запусків у Chromium. У повторах 1, 3 і 5 першим запускали Anvil, у 2 і 4 – SQLite."
    )
    par(
        "Час вимірювали від створення пропозиції № 2 до отримання квитанції про виплату. В обох варіантах ті самі 32 виборці фіксували та розкривали голоси. Модель lr-dbscan-v1 обробляла однакові профілі."
    )
    table(
        "Таблиця 15 – Тривалість сценарію та парні різниці, с",
        ["Пара", "Перший запуск", "Anvil", "SQLite", "Anvil − SQLite"],
        [
            [r.repeat, r.first, fmt(r.anvil_s, 3), fmt(r.sqlite_s, 3), signed(r.delta_s)]
            for r in pairs.itertuples()
        ]
        + [["Медіана", "–", fmt(a, 3), fmt(s, 3), signed(delta)]],
        [2.45, 3.85, 3.05, 3.05, 4.1],
    )
    par(
        "В усіх запусках збіглися десять позначок моделі. Вага голосів «за» зменшилася з 464 до 452 DGT, «проти» – з 536 до 428 DGT. Сумарна вага 880 DGT перевищила кворум у 200 DGT. Пропозицію ухвалили з перевагою у 24 DGT."
    )
    figure("E10_time.png", "Рисунок 2.11 – Час від створення пропозиції до квитанції claim")
    verdict = "підтверджено" if delta > 0 else "не підтверджено"
    par(
        f"У {wins} із 5 пар швидшим був сервер із SQLite. Різниця часу Anvil − SQLite змінювалася від {signed(pairs.delta_s.min())} до {signed(pairs.delta_s.max())} с. Медіана п’яти парних різниць становила {signed(delta)} с. За критерієм E10 гіпотезу {verdict}."
    )

    par("2.5.2 Читання рішень і фіксація голосів під навантаженням", 3, new=True)
    par(
        "У 80 хвилях за методикою E03 клієнти одночасно читали рішення для 32 виборців або фіксували голоси в новій пропозиції."
    )
    par(
        "У таблиці наведено медіани п’яти хвиль і суму помилок. Кількість успішних дій ділили на час хвилі з тайм-аутами. Затримку p95 обчислювали за успішними діями."
    )
    agg = waves.groupby(["condition", "clients", "system"])[["rate", "p50_ms", "p95_ms"]].median()
    counts = waves.groupby(["condition", "clients", "system"]).failed.sum()
    rows = []
    for mode, name in [("read", "Читання"), ("write", "Запис")]:
        for n in env["simultaneous"]:
            rows.append(
                [
                    name,
                    n,
                    *[
                        fmt(agg.loc[(mode, n, system), metric], 1)
                        for metric in ("rate", "p95_ms")
                        for system in ("Anvil", "SQLite")
                    ],
                    *[fmt(counts.loc[(mode, n, system)]) for system in ("Anvil", "SQLite")],
                ]
            )
    table(
        "Таблиця 16 – Результати навантаження (A – Anvil, S – SQLite)",
        ["Дія", "Клієнти", "A, оп./с", "S, оп./с", "p95 A, мс", "p95 S, мс", "Збої A", "Збої S"],
        rows,
        [2.1, 1.9, 2, 2, 2.5, 2.5, 1.75, 1.75],
    )
    failed = int(waves.failed.sum())
    total = int(waves.clients.sum())

    fractions = [100 * g.failed.sum() / g.clients.sum() for _, g in waves.groupby("system", sort=True)]
    if failed:
        kind, number = errors.most_common(1)[0]
        label = {
            "TimeoutError": "перевищення часу очікування",
            "ConnectionResetError": "розрив з’єднання",
            "ConnectionRefusedError": "відмова у з’єднанні",
        }.get(kind, kind)
        par(
            f"Із {fmt(total)} спроб успішними були {fmt(total - failed)}. Частка помилок в Anvil становила {fmt(fractions[0], 1)} %, у SQLite – {fmt(fractions[1], 1)} %. Найчастіша помилка – {label} ({fmt(number)} із {fmt(failed)}). Збій клієнта не доводить втрати запису."
        )
    else:
        par(
            f"Усі {fmt(total)} спроб у 80 хвилях завершилися успішно. За 200 клієнтів кожна система опрацювала по 1 000 запитів кожного типу."
        )
    figure("E10_load.png", "Рисунок 2.12 – Медіани та діапазони пропускної здатності")

    writes = waves[(waves.condition == "write") & (waves.clients == 200)]
    written = writes.groupby("system")[["success", "clients"]].sum()
    confirmed_pct = 100 * written.success / written.clients
    par(
        f"За 200 клієнтів частка підтверджених записів в Anvil становила {fmt(confirmed_pct['Anvil'], 1)} %, у SQLite – {fmt(confirmed_pct['SQLite'], 1)} %. До Anvil транзакції надходили напряму, а до SQLite запити проходили через HTTP-сервер. За цими вимірами неможливо відокремити затримку бази даних від черги на сервері."
    )

    par("2.5.3 Оцінка доцільності блокчейну", 3, new=True)
    par(
        f"В обох системах годинник переводили до кінця фаз фіксації, розкриття й затримки виплати. Медіана часу на ці переходи становила {fmt(med('Anvil', 'advance_s'), 3)} с в Anvil та {fmt(med('SQLite', 'advance_s'), 3)} с у SQLite. Ураховано час роботи браузера й очікування служби, яка кожні 3 с перевіряла готовність до аналізу."
    )
    gas = med("Anvil", "gas")
    table(
        "Таблиця 17 – Порівняння архітектур за результатами E10",
        ["Критерій", "Смартконтракти в Anvil", "Сервер із SQLite"],
        [
            ["Час сценарію", f"Медіана {fmt(a, 3)} с", f"Медіана {fmt(s, 3)} с"],
            [
                "Читання за 200 клієнтів",
                *[fmt(agg.loc[("read", 200, k), "rate"], 1) + " оп./с" for k in ("Anvil", "SQLite")],
            ],
            [
                "Запис за 200 клієнтів",
                *[fmt(agg.loc[("write", 200, k), "rate"], 1) + " оп./с" for k in ("Anvil", "SQLite")],
            ],
            [
                "Вартість циклу",
                f"72 транзакції, медіана {fmt(gas)} од. газу. У локальній мережі реальних витрат ETH немає.",
                "Комісії мережі немає. Потрібні ресурси сервера, диска та резервного копіювання.",
            ],
            [
                "Виплата",
                "Скарбниця резервує кошти. Отримувач викликає claim і отримує тестовий ETH.",
                "Сервер зараховує суму на внутрішній баланс без переказу ETH.",
            ],
            [
                "Виявлення змін",
                "Підміну файлу можна виявити за хешем моделі, даних або звіту в контракті.",
                "Адміністратор із доступом до БД може одночасно замінити звіт і його хеш.",
            ],
            [
                "Незалежний аудит",
                "Можна звірити події, квитанції й стан контрактів. Для повторення аналізу потрібні файли оракула.",
                "Перевірка залежить від доступу до журналу сервера та незалежної копії даних.",
            ],
            [
                "Доступність",
                "Потрібні RPC, оракул і доступ до його даних. У досліді використовувався один вузол.",
                "Відмова єдиного сервера зупиняє обробку. Потрібне відновлення з копії.",
            ],
            [
                "Супровід",
                "Чотири контракти, ролі, вузол, оракул, API та сховище.",
                "Один застосунок, модель і база SQLite у режимі WAL. Записи виконуються послідовно.",
            ],
        ],
        [3.5, 6.5, 6.5],
    )
    par(
        "У кожній парі один раз виплачено 0,01 ETH в Anvil і відповідну суму на внутрішній баланс у SQLite. Невиплаченого залишку не було. Оператор може перезапустити Anvil, тож один локальний вузол не дає гарантій незалежного зберігання історії."
    )
    par("Проміжний висновок", 3)
    par(
        "Для невеликого внутрішнього голосування з довіреним адміністратором доцільно обрати SQLite. Перед збільшенням навантаження слід перевірити чергу HTTP-сервера. Для DAO витрати на блокчейн виправдані, якщо учасники мають незалежно перевіряти підрахунок голосів і виплати зі спільної скарбниці."
    )
    d.save(path)
