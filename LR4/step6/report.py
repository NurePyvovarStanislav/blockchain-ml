from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import CONTRACTS, charts
from . import OUT as PUBLIC


def fmt(v, n=0):
    return f"{v:,.{n}f}".replace(",", " ").replace(".", ",")


def make(meta, t, c, g, r, extra, checks):
    charts.draw(c, g, r)
    path = PUBLIC / "LR4_Step6.docx"
    d = Document()
    d.core_properties.author = "Станіслав Пивовар"
    d.core_properties.title = "Лабораторна робота №4. Безпека"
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
                p.add_run(str(v)).font.size = Pt(10.5 if title.startswith("Таблиця 18") else 11)
                if not i:
                    fill = OxmlElement("w:shd")
                    fill.set(qn("w:fill"), "EBF0F3")
                    c._tc.get_or_add_tcPr().append(fill)

    def figure(name, caption, width=15.3):
        p = d.add_paragraph()
        p.alignment = Align.CENTER
        f = p.paragraph_format
        f.first_line_indent = Pt(0)
        f.space_before = Pt(5)
        f.line_spacing = 1
        f.keep_with_next = True
        picture = p.add_run().add_picture(str(PUBLIC / name), width=Cm(width))
        # Word can hide the unused right margin of an alert without modifying the PNG.
        trim = {"rpc.png": 38000, "transaction.png": 30000, "deadline.png": 30000}.get(name)
        if trim:
            clip = OxmlElement("a:srcRect")
            clip.set("r", str(trim))
            picture._inline.graphic.graphicData.pic.blipFill.insert(1, clip)
            picture.height = round(picture.height * 100000 / (100000 - trim))
        p = par(caption, caption=True)
        p.alignment = Align.CENTER
        p.paragraph_format.keep_with_next = False

    par("2.6 Крок 6. Безпека", 2)
    par("2.6.1 Остаточна модель загроз STRIDE", 3)
    par(
        "Зберегли вісім загроз із ЛР 1 й додали заперечення дії (T-09) та недоступність сховища оракула (T-10)."
    )
    table(
        "Таблиця 18 – Загрози для голосування в DAO та залишкові ризики",
        ["Код і клас", "Компонент і сценарій", "Реалізований захист", "Залишковий ризик"],
        [
            [
                "T-01\nS",
                "DAO. Одна особа голосує з кількох адрес",
                "LR і DBSCAN. Контракт залишає 25 % ваги позначеного голосу",
                "Пропущені адреси зберігають повну вагу",
            ],
            [
                "T-02\nS",
                "Оракул. Стороння особа отримує його ключ",
                "Перевірка адреси оракула, заміна ключа, пауза. Прямої виплати немає",
                "До заміни ключа можливий хибний звіт",
            ],
            [
                "T-03\nT",
                "Реєстр. Повтор мітки чи підміна звіту",
                "SHA-256 файлів, лічильник і rollingHash, унікальність адреси в пропозиції",
                "Узгоджений звіт може містити хибну мітку",
            ],
            [
                "T-04\nE",
                "Скарбниця. Завчасна чи повторна виплата",
                "Затримка, одноразовий резерв, обнулення вимоги, nonReentrant",
                "Кошти може бути призначено помилковій адресі",
            ],
            [
                "T-05\nI",
                "Браузер. Розкриття вибору до фази Reveal",
                "Випадкова сіль. Хеш враховує адресу виборця та номер пропозиції",
                "Сторонній доступ до сесії розкриває вибір",
            ],
            [
                "T-06\nD",
                "RPC. Втрата зв’язку або зміна блоку з подією",
                "Перевірка хешу блоку, повтор запиту та звірка стану з контрактом",
                "Затримка до дедлайну зупиняє виконання",
            ],
            [
                "T-07\nT",
                "ML. Зміна моделі чи вхідних даних",
                "Контрольні суми, перевірка версії та хешу моделі",
                "Хибні первинні дані можуть мати коректний хеш",
            ],
            [
                "T-08\nE",
                "DAO. Зміна ролей за викраденим ключем адміністратора",
                "Перевірка ролей, події зміни прав, фіксація версії",
                "У демонстрації один ключ має кілька ролей",
            ],
            [
                "T-09\nR",
                "DAO. Відправник заперечує запис міток",
                "Адреса відправника, квитанція та події з номером пропозиції",
                "Адреса не встановлює особу власника ключа",
            ],
            [
                "T-10\nD",
                "SQLite. Файл недоступний під час запису міток",
                "Журнал WAL, збережені операції та звірка з DAO після перезапуску",
                "Видалення файлу потребує резервної копії",
            ],
        ],
        [1.8, 4.55, 5.55, 4.6],
    )
    par(
        "S – підміна особи, T – зміна даних, R – заперечення дії, I – розголошення, D – відмова в обслуговуванні, E – підвищення привілеїв."
    )
    par(
        "Наслідок T-01 видно з результатів E05. Модель пропустила 195 із 240 Sybil-адрес. Голоси цих адрес зберігають повну вагу, навіть коли всі технічні перевірки звіту пройдено."
    )

    def run_range(seq, decimals=0):
        a, b = fmt(min(seq), decimals), fmt(max(seq), decimals)
        return a if a == b else a + "–" + b

    def stat(name, metric):
        return c[(c.condition == name) & (c.metric == metric)]

    def ratio(key, metric):
        m = stat(key, metric)
        return run_range(m.hits) + " / " + run_range(m.total)

    def minimum(key, metric):
        return fmt(stat(key, metric).value.min(), 2)

    import re

    match = re.search(r"\d+\.\d+\.\d+", meta["forge"])
    forge = match[0] if match else meta["forge"]
    par("2.6.2 Покриття смартконтрактів (E11)", 3, new=True)
    par(
        "Очікували щонайменше 35 успішних тестів за запуск, жодної відмови та покриття від 85 % окремо для рядків і гілок."
    )
    par(
        f"На стенді {meta['os'].split('-')[0]} із Python {meta['python']}, Forge {forge} та Solidity {meta['solc']} виконали п’ять пар запусків forge test і forge coverage. Для кожної пари задали одне початкове значення генератора в діапазоні {min(meta['seeds'])}–{max(meta['seeds'])}."
    )
    table(
        "Таблиця 19 – Покриття власних контрактів за даними LCOV",
        ["Контракт", "Рядки, од.", "Гілки, од.", "Рядки, мін. %", "Гілки, мін. %"],
        [
            [
                name if name != "Total" else "Разом",
                ratio(name, "lines"),
                ratio(name, "branches"),
                minimum(name, "lines"),
                minimum(name, "branches"),
            ]
            for name in (*CONTRACTS, "Total")
        ],
        [4.65, 2.95, 2.8, 3.05, 3.05],
    )
    par(
        "Частку обчислили як відношення кількості покритих елементів до їх загальної кількості. У підсумку врахували лише чотири контракти з LR2/src. Тести та залежності виключили."
    )
    figure("E11.png", "Рисунок 2.13 – Мінімальне покриття за п’ять запусків Forge")
    line_min = stat("Total", "lines").value.min()
    branch_min = stat("Total", "branches").value.min()
    passed = t.groupby("repeat").value.sum()
    suites = t.groupby("repeat").condition.nunique()
    par(
        f"За один запуск пройшло {run_range(passed)} із {run_range(t.groupby('repeat').size())} тестів у {run_range(suites)} наборах. За п’ять запусків зафіксовано {int(t.status.eq('Failure').sum())} невдалих і {int(t.status.eq('Skipped').sum())} пропущених тестів. "
        + (
            f"Мінімальне покриття рядків і гілок перевищило поріг відповідно на {fmt(line_min - 85, 2)} та {fmt(branch_min - 85, 2)} в. п."
            if min(line_min, branch_min) > 85
            else "Порівняння з порогом наведено на рисунку 2.13."
        )
    )
    par(
        ("Вимогу NFR-06 виконано. " if checks[0] else "Вимогу NFR-06 не виконано. ")
        + "Тести охопили ролі, строки та виплати. Покриття показує, які гілки виконувалися. Воно не гарантує перевірки всіх послідовностей дій."
    )

    par("2.6.3 Перевірка цілісності та прав доступу (E12)", 3, new=True)
    par(
        "Очікували, що система відхилить усі 25 некоректних дій без зміни стану пропозиції й скарбниці. У кожній із п’яти серій на окремому вузлі Anvil спочатку перевіряли коректний варіант дії."
    )

    def count(data, key):
        z = data[data.condition == key]
        return f"{int(z.value.sum())}/{len(z)}"

    table(
        "Таблиця 20 – Реакція системи на некоректні дії",
        ["Сценарій", "Коректний варіант", "Фактична реакція", "Відхилено"],
        [
            [scenario, positive, g[g.condition == key].observed.iloc[0], count(g, key)]
            for key, scenario, positive in [
                ("file", "Зміна копії звіту", "Оригінал звіту"),
                ("role", "Виклик від адміністратора", "Виклик від оракула"),
                ("version", "Інша версія моделі", "Версія пропозиції"),
                ("duplicate", "Одна адреса двічі", "Різні адреси"),
                ("closed", "Повторне завершення", "Перше завершення"),
            ]
        ],
        [4.75, 4.4, 4.8, 2.55],
    )
    par(
        "У 20 випадках перевірили причину відмови через eth_call і статус 0 у квитанції транзакції. Дублікат адреси скасував усю партію."
    )
    figure("E12.png", "Рисунок 2.14 – Частка відхилених спроб за сценаріями E12", 13.8)
    par(
        "У решті п’яти спроб до копії звіту додали пробіл. Значення полів JSON збереглися, а SHA-256 змінився. Браузер виявив це локально."
    )
    figure("file.png", "Рисунок 2.15 – Перевірка зміненої копії звіту в Chromium", 11.8)
    par(
        ("Вимогу NFR-07 виконано. " if checks[1] else "Вимогу NFR-07 не виконано. ")
        + f"Відхилено {int(g.value.sum())} із {len(g)} спроб. "
        + (
            "Пропозиція, мітки та баланс скарбниці не змінилися."
            if g.before.eq(g.after).all()
            else "Виявлено зміну контрольного стану."
        )
    )

    par("2.6.4 Повторна доставка подій і відновлення (E13)", 3, new=True)
    par(
        "Очікували, що рішення не дублюватимуться, а без повного аналізу виплата буде неможливою. У кожній із п’яти серій 32 виборці розглянули чотири пропозиції."
    )
    par(
        "Для першої пропозиції п’ять разів повторили доставку події після перезапуску оракула. Для решти трьох імітували збої після запису п’яти міток із десяти."
    )
    table(
        "Таблиця 21 – Стан системи до та після відмови або повтору",
        ["Умова", "Мітки, од.", "Операції оракула, од.", "Результат перевірки", "Успішно"],
        [
            [
                label,
                f"{s.applied_before} → {s.applied_after}",
                f"{s.txs_before} → {s.txs_after}",
                result,
                count(r, key),
            ]
            for key, label, result in [
                ("replay", "Повтор події", "Нове рішення не створено"),
                ("rpc", "Збій RPC", "Повторний запит спрацював"),
                ("sqlite", "Недоступна SQLite", "Роботу відновлено з другої партії"),
                ("deadline", "Оракул відсутній до дедлайну", "Стан Expired, резерву немає"),
                ("transaction", "Виклик execute під час паузи", "Стан Queued, кошти не списано"),
            ]
            for s in [r[r.condition == key].iloc[0]]
        ],
        [3.7, 2.45, 2.85, 5.1, 2.4],
    )
    par(
        "Звіряли журнал SQLite, події, appliedCount, rollingHash та баланс. Після повторів у журналі залишилися ті самі чотири операції – початок аналізу, дві партії міток і завершення."
    )
    figure("E13.png", "Рисунок 2.16 – Кількість перевірок і порушень за типом збою")
    par(
        "Після відновлення RPC чи SQLite всі десять аналізів завершилися вчасно. Результат щоразу становив 452 DGT «за» і 428 DGT «проти»."
    )
    par(
        "Якщо оракул не встигав до дедлайну, п’ять міток зберігалися, а контракт блокував фіналізацію та виплату."
    )

    par("2.6.5 Повідомлення інтерфейсу та межі перевірки", 3, new=True)
    par(
        "Збої RPC та SQLite дали однакове повідомлення в Chromium. Під час збою SQLite відкривали завершену пропозицію з тієї самої бази."
    )
    figure("rpc.png", "Рисунок 2.17 – Повідомлення про недоступність вузла або даних")
    par(
        "Причину визначили за помилкою RPC або кодом SQLITE_CANTOPEN. Звіти зберігаються в SQLite. IPFS у проєкті не використовується."
    )
    figure("deadline.png", "Рисунок 2.18 – Стан пропозиції після спливу строку аналізу")
    par(
        "Стан Expired остаточний. Пауза лише відклала виконання. Після її зняття в кожній серії відбулася одна виплата 0,01 ETH в Anvil."
    )
    figure("transaction.png", "Рисунок 2.19 – Відхилення дії під час паузи DAO")
    par("Перевірки API та моделі провели окремо від 25 спроб E12.")
    table(
        "Таблиця 22 – Додаткові перевірки API та моделі",
        ["Компонент", "Коректний варіант", "Зміна й реакція системи", "Відхилено"],
        [
            [
                "API",
                "Локальний Origin, HTTP 200, мережа 31337",
                "Інше походження запиту, HTTP 403",
                count(extra, "api"),
            ],
            [
                "Модель",
                "Оригінальний файл lr-dbscan-v1 прийнято",
                "Додано байт пробілу. Хеш моделі не збігся",
                count(extra, "model"),
            ],
        ],
        [3.1, 5, 5.75, 2.65],
    )
    par(
        "API відхилив запит з іншим Origin. Зміна навіть одного байта заблокувала завантаження копії моделі ще до прогнозування."
    )
    par("Проміжний висновок", 3)
    par(
        (
            "Вимоги NFR-06, NFR-07 і NFR-08 виконано."
            if all(checks)
            else "Виконання вимог зафіксовано у зведенні NFR."
        )
        + (
            f" У {len(r)} перевірках E13 не зафіксовано дублікатів, втрат даних чи хибних виплат."
            if checks[2]
            else " Під час відновлення виявлено порушення (рисунок 2.16)."
        )
        + " Відновлення перевірили після тимчасового збою SQLite. Видалення бази не моделювали."
    )
    d.save(path)
