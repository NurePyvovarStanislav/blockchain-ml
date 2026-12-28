from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from . import FINAL
from . import OUT as PUBLIC


def fmt(v, n=0):
    return f"{v:,.{n}f}".replace(",", " ").replace(".", ",")


def write(path, m, ci, b, c, learning, e, env, reg, cfg, checks):
    d = Document()
    d.core_properties.author = "Пивовар С. Є."
    d.core_properties.title = "Лабораторна робота №4. Якість і стійкість моделі"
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

    def f(v):
        return fmt(v, 4)

    def span(s, places=4):
        return fmt(s.min(), places) + "–" + fmt(s.max(), places)

    def result(code):
        return "виконано" if checks[code][1] else "не виконано"

    z = m.loc[FINAL]
    rule = m.loc["Rule"]
    lr = m.loc["LR"]
    par("2.4 Крок 4. Якість і стійкість моделі", 2)
    par("2.4.1 Порівняння з базовим методом (E05)", 3)
    par(
        "П’ять методів із налаштуваннями ЛР 3 порівняно на 1 200 адресах тестової вибірки ЛР 1, серед яких 240 Sybil-адрес. Правило об’єднує від трьох адрес за спільним першим неслужбовим джерелом. Усі п’ять повторів дали однакові прогнози."
    )
    table(
        "Таблиця 10 – Якість на тестовій вибірці",
        ["Метод", "TP", "FP", "FN", "Precision", "Recall", "F1 адрес", "Парна F1"],
        [
            [
                {"Rule": "Правило", FINAL: "LR + DBSCAN"}.get(k, k),
                fmt(r.tp),
                fmt(r.fp),
                fmt(r.fn),
                f(r.precision),
                f(r.recall),
                f(r.f1),
                f(r.pair_f1) if k in (FINAL, "Rule") else "–",
            ]
            for k, r in m.iterrows()
        ],
        [3.3, 1.15, 1.15, 1.15, 2.35, 2.25, 2.45, 2.7],
    )
    par(
        f"Найвищу F1 адрес дала LR. Після DBSCAN кількість хибних позначок зменшилася на {fmt(lr.fp - z.fp)}, проте модель пропустила ще {fmt(lr.tp - z.tp)} Sybil-адрес. Вона відновила {fmt(z.correct_pairs)} із {fmt(z.true_pairs)} еталонних пар. До еталону включено й пропущені пари. Шумові точки не утворюють спільної групи."
    )
    figure("E05.png", "Рисунок 2.6 – F1 методів і зіставлення LR + DBSCAN з цілями ЛР 1")
    par(
        f"Для 2 000 парних бутстреп-вибірок із поверненням використано {fmt(cfg['blocks'])} блоків адрес, пов’язаних власником або першим неслужбовим джерелом. Різниця F1 між LR + DBSCAN і правилом становить {f(z.f1 - rule.f1)}. Її 95 % довірчий інтервал [{f(ci.loc['delta', 'low'])} … {f(ci.loc['delta', 'high'])}] містить нуль. Статистично значущої переваги не виявлено. NFR-01 {result('NFR-01')}, NFR-02 {result('NFR-02')}."
    )

    par("2.4.2 Час аналізу 5 000 профілів (E06)", 3, new=True)
    par(
        "Для вимірювання швидкодії відібрано 3 000 профілів із train і по 1 000 із validation та test. Ознаки підготовлено окремо в кожному вікні. Мітки класів для вимірювання не використовувалися."
    )
    par(
        f"Стенд – {env['system']}, {env['cpu']}, Python {env['python']}. Обчислення виконано в одному потоці. Після прогріву проведено п’ять вимірів без збору історії, навчання та запитів RPC."
    )
    cols = ["transform_s", "lr_s", "distance_s", "dbscan_s", "total_s"]
    table(
        "Таблиця 11 – Тривалість етапів аналізу, с",
        ["Повтор", "Ознаки", "LR", "Відстані", "DBSCAN", "Разом"],
        [[fmt(r.run), *[fmt(r[k], 6) for k in cols]] for _, r in b.iterrows()]
        + [["Медіана", *[fmt(b[k].median(), 6) for k in cols]]],
        [2.3, 2.8, 2.7, 2.9, 2.9, 2.9],
    )
    par(
        f"LR відібрала {fmt(b.candidates.iloc[0])} кандидатів. Матрицю відстаней побудовано лише для них. DBSCAN сформував {fmt(b.clusters.iloc[0])} груп, до яких увійшло {fmt(b.marked.iloc[0])} адрес."
    )
    figure("E06.png", "Рисунок 2.7 – Час обробки партії та межа NFR-03")
    stage = {
        "transform_s": "перетворення ознак",
        "lr_s": "прогноз LR",
        "distance_s": "обчислення відстаней",
        "dbscan_s": "кластеризацію",
    }
    major = b[cols[:-1]].median().idxmax()
    par(
        f"Медіана повного часу становить {fmt(b.total_s.median(), 6)} с за граничного значення 30 с. NFR-03 {result('NFR-03')}. Найбільше часу витрачено на {stage[major]}. Зі збільшенням частки кандидатів зросте кількість пар для порівняння."
    )

    par("2.4.3 Стійкість до помилок у голосах (E07)", 3, new=True)
    par(
        f"У копії тестової історії змінено вибір 1 ↔ 2 для 10, 20 і 30 % із {fmt(c.votes.iloc[0])} голосів. Для кожного з п’яти повторів сформовано одну випадкову перестановку. Кожний наступний рівень шуму охоплював усі попередні зміни."
    )
    par(
        "Для кожної копії заново обчислено узгодженість голосів і відстані між кандидатами. Час голосування, джерела фінансування й еталонні мітки залишено без змін."
    )
    table(
        "Таблиця 12 – Медіани та межі зміни F1 за п’ять повторів",
        [
            "Шум",
            "Змінено голосів",
            "F1 адрес",
            "Мін.–макс. F1 адрес",
            "Парна F1",
            "Мін.–макс. парної F1",
        ],
        [
            [
                f"{pct} %",
                fmt(g.flipped.iloc[0]),
                f(g.f1.median()),
                span(g.f1),
                f(g.pair_f1.median()),
                span(g.pair_f1),
            ]
            for pct, g in c.groupby("percent")
        ],
        [1.6, 1.95, 2.25, 4.15, 2.3, 4.25],
    )
    high = c[c.percent == 30]
    par(
        f"За 30 % шуму змінилася узгодженість голосів для {span(high.changed_agreement, 0)} адрес. У {fmt((high.tp > z.tp).sum())} із 5 повторів модель виявила ще одну Sybil-адресу. Кількість хибних позначок залишилася на рівні {fmt(z.fp)}."
    )
    figure("E07.png", "Рисунок 2.8 – Медіана F1 та діапазон від мінімуму до максимуму")
    par(
        f"Медіанне падіння F1 за 30 % шуму становить {f(high['drop'].median())} за допустимого значення 0,05. Одна з можливих причин стійкості – незмінність джерел фінансування, вага яких у відстані становить 0,55. Результат стосується лише випадкових помилок у попередніх голосах."
    )

    par("2.4.4 Залежність якості LR від обсягу навчання (E08)", 3, new=True)
    par(
        f"Навчальну вибірку поділено на {fmt(learning.blocks.max())} блоки за тим самим правилом, що й в E05. Для п’яти порядків блоків сформовано вкладені підмножини. На кожній заново обчислено ознаки, параметри обробки й коефіцієнти LR."
    )
    par(
        "Для всіх 25 моделей використано C = 10, поріг 0,50 та ті самі 1 200 адрес validation. Метрика F₀,₅ надає більшої ваги точності позначок."
    )
    table(
        "Таблиця 13 – Результати LR на валідаційній вибірці",
        ["Частка блоків", "Блоки", "Адреси, медіана", "F1, медіана", "F1, мін.–макс.", "F₀,₅, медіана"],
        [
            [
                f"{pct} %",
                fmt(g.blocks.iloc[0]),
                fmt(g.addresses.median()),
                f(g.f1.median()),
                span(g.f1),
                f(g.f05.median()),
            ]
            for pct, g in learning.groupby("percent")
        ],
        [2.3, 1.95, 2.55, 2.75, 4.05, 2.9],
    )
    par(
        "Під час переходу від 20 до 40 % блоків медіана F1 знизилася. На малих підмножинах результат залежав від того, які саме групи потрапили до навчання. На повній вибірці склад усіх п’яти повторів збігся."
    )
    figure("E08.png", "Рисунок 2.9 – Криві навчання LR та медіани за п’ятьма повторами")
    curve = learning.pivot(index="seed", columns="percent", values="f1")
    par(
        f"Медіана парного приросту F1 від 20 до 100 % становить {f((curve[100] - curve[20]).median())}, від 80 до 100 % – {f((curve[100] - curve[80]).median())}. В обох порівняннях повна вибірка дала кращий результат у всіх п’яти повторах. Подальший приріст за межами 3 600 адрес потребує окремої перевірки."
    )

    par("2.4.5 Порівняння версій у SybilRegistry (E09)", 3, new=True)
    par(
        "У локальній мережі Anvil зареєстровано lr-dbscan-v1 і lr-dbscan-v2. Для v2 посилено регуляризацію LR, зменшивши C з 10 до 1. Навчальні дані, 23 ознаки, поріг 0,50 та параметри DBSCAN збережено."
    )
    par(
        "У кожному з п’яти парних запусків SHA-256 обох файлів збіглися з відповідними modelHash у реєстрі. Хеш вхідних даних для 1 200 адрес також збігся. Усі повтори кожної версії дали однакові прогнози."
    )
    v = e[e.run == 1]
    table(
        "Таблиця 14 – Результати двох зареєстрованих версій",
        ["Версія", "C", "TP", "FP", "Recall", "F1 адрес", "Парна F1", "Групи"],
        [
            [r.version[-2:], r.C, r.tp, r.fp, f(r.recall), f(r.f1), f(r.pair_f1), r.clusters]
            for r in v.itertuples()
        ],
        [2.1, 1.1, 1.4, 1.4, 2.6, 2.75, 3.05, 2.1],
    )
    v1, v2 = list(v.itertuples())
    par(
        f"Позначки змінилися для {reg['changed_marks']} адрес. Кількість груп у кожній версії становить {v1.clusters}. За складом збіглися лише {reg['identical_groups']} з них."
    )
    figure("E09.png", "Рисунок 2.10 – Хибні позначки й повнота двох версій")
    par(
        f"У v2 кількість хибних позначок зменшилася з {v1.fp} до {v2.fp}. Водночас повнота знизилася з {fmt(v1.recall * 100, 2)} % до {fmt(v2.recall * 100, 2)} %. Критерій переваги v2 не виконано. Активною в локальному реєстрі залишилася v1."
    )
    par("Проміжний висновок", 3)
    par(
        f"Вимогу щодо часу аналізу {result('NFR-03')}. Основне обмеження моделі – низька повнота. Із 240 Sybil-адрес пропущено {fmt(z.fn)}. Збільшення навчальної вибірки покращило F1 на validation, однак перевагу LR + DBSCAN над правилом на test статистично не підтверджено."
    )
    d.save(path)
