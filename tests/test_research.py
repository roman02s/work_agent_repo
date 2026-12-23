"""Проверка CLI в отдельных временных каталогах без сети и пользовательских файлов."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "research.py"
BRIEF = """# Бриф
| ID | Критерий | Роль | После | Статус | Пусто | Основание | Следующий шаг |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Q1 | Найти объёмы | источники | - | готово | 0 | S01 | - |
| Q2 | Сверить долю | анализ | Q1 | готово | 0 | S01 | - |
| Q3 | Проверить охват | критика | - | предел | 0 | Нет знаменателя | Запросить размер группы |
"""
SOURCES = """# Реестр

## S01

D1 | v1 | проверен | Таблица 1
[Ведомость](a.csv). Две партии, всего 80 единиц.

## S02

D1 | v1 | частично | Строка 3
[Обзор](b.txt). Пересказ ведомости.

## S03

D2 | v2 | проверен | Раздел 2
[Описание](c.txt). Нет сведений о размере группы.
"""
REPORT = """# Выводы

## Краткий ответ

Доля первой партии 25%. [S01](sources.md#s01) <!-- Q2 -->

## Данные

Из 80 единиц 20 в первой партии. [S01](sources.md#s01) [S02](sources.md#s02) <!-- Q1 -->
Расчёт даёт 25%. [S01](sources.md#s01) <!-- Q2 --> <!-- calc 100*20/80 = 25 % -->
Охват определить нельзя. [S03](sources.md#s03) <!-- Q3 -->

Заметка читателя.
"""


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "case"
        self.folder.mkdir()
        self.write("brief.md", BRIEF)
        self.write("sources.md", SOURCES)
        self.write("report.md", REPORT)
        self.add_originals()

    def add_originals(self):
        self.write("a.csv", "Партия,Количество\nА,20\nБ,60\nВсего,80\n")
        self.write("b.txt", "В двух партиях всего 80 единиц.")
        self.write("c.txt", "Охват не указали.")

    def cli(self, command, *args, error=None):
        call = subprocess.run([sys.executable, str(SCRIPT), command, str(self.folder), *args],
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(call.returncode, int(error is not None), call.stderr + call.stdout)
        if error is not None:
            self.assertIn(error, call.stderr)
        return call.stdout

    def write(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")

    def read(self, name):
        return (self.folder / name).read_text(encoding="utf-8")

    def approved(self):
        self.cli("start")
        self.cli("review", "Q1", "Q2", "Q3")
        self.cli("check", "--finish")


class Workflow(WorkflowCase):
    def test_from_templates(self):
        self.folder /= "new"
        self.cli("start")
        self.add_originals()
        for name in ("brief.md", "report.md", "sources.md"):
            self.assertEqual(self.read(name), (ROOT / "templates" / name).read_text(encoding="utf-8"))
        self.cli("check", error="критерий")
        self.write("brief.md", self.read("brief.md").replace("Заполнить критерий", "Проверить факт"))
        self.assertIn("evidence_researcher", self.cli("plan"))
        self.write("brief.md", BRIEF)
        self.write("sources.md", self.read("sources.md") + SOURCES)
        self.write("report.md", self.read("report.md").replace("## Краткий ответ", REPORT))
        self.cli("review", "Q1", "Q2", "Q3")
        self.cli("check", "--finish")

    def test_resume_after_checkpoint(self):
        self.cli("start")
        saved = BRIEF.replace("Q1 | готово | 0 | S01 | -", "Q1 | поиск | 0 | - | Проверить базу")
        self.write("brief.md", saved)
        self.cli("start")
        self.assertEqual(self.read("brief.md"), saved)
        plan = self.cli("plan")
        self.assertIn("Q2 · research_analyst", plan)
        self.assertNotIn("Q1 · evidence_researcher", plan)
        self.assertIn("Проверить базу", self.cli("diff"))
        self.cli("review", "Q2", error="не завершён")

    def test_dependencies_and_parallelism(self):
        rows = BRIEF.replace("готово | 0 | S01 | -", "поиск | 0 | - | Найти")
        rows = rows.replace("предел | 0 | Нет знаменателя", "поиск | 0 | -")
        for k in (4, 5, 6):
            role = "ведущий" if k == 6 else "анализ"
            rows += f"| Q{k} | Подзадача | {role} | - | поиск | 0 | - | Проверить |\n"
        self.write("brief.md", rows)
        plan = self.cli("plan")
        self.assertIn("Q1 · evidence_researcher", plan)
        self.assertNotIn("Q2 ·", plan)
        self.assertIn("Q3 · critical_reviewer", plan)
        self.assertIn("Q4 · research_analyst", plan)
        self.assertNotIn("Q5 ·", plan)
        self.assertIn("Q6 · ведущий", plan)

    def test_invalid_graph(self):
        for dep in ("Q2", "Q9", "Q1"):
            with self.subTest(dep=dep):
                self.write("brief.md", BRIEF.replace("источники | -", f"источники | {dep}"))
                self.cli("plan", error="зависимость")
        self.write("brief.md", BRIEF + BRIEF)
        self.cli("plan", error="повторный ID")

    def test_failure_empty_search_and_interpretation(self):
        for state, misses, action in [("сбой", 1, "способ доступа"), ("поиск", 1, "ищите"),
                                      ("поиск", 2, "смените поисковый"), ("сверка", 0, "оригиналом")]:
            with self.subTest(state=state, misses=misses):
                self.write("brief.md", BRIEF.replace("готово | 0 | S01 | -",
                                                      f"{state} | {misses} | Попытка | Проверить", 1))
                self.assertIn(action, self.cli("plan"))
        self.write("brief.md", BRIEF.replace("готово | 0 | S01 | -", "сбой | 1 | - | Проверить", 1))
        self.cli("plan", error="основания")

    def test_explicit_limit_without_source(self):
        self.write("brief.md", BRIEF.replace("Q1 | готово | 0 | S01 | -",
                                             "Q3 | поиск | 0 | - | Проверить"))
        self.write("report.md", REPORT.replace("[S03](sources.md#s03)", ""))
        self.assertIn("Учтите ограничения Q3", self.cli("plan"))
        self.cli("review", "Q3")
        self.write("brief.md", BRIEF.replace("предел", "готово"))
        self.cli("review", "Q3", error="нет опоры")

    def test_no_completion_without_review_or_coverage(self):
        self.cli("check", error="сверка")
        self.cli("review", "Q2", error="сначала проверьте")
        self.write("report.md", REPORT.replace("<!-- Q3 -->", ""))
        self.cli("check", error="метку")
        self.write("report.md", REPORT.replace("## Краткий ответ", "## Иное"))
        self.cli("check", error="кратком ответе")
        self.write("report.md", REPORT.replace("Доля первой", "Лишний тезис.\nДоля первой"))
        self.cli("check", error="метку")

    def test_sources_and_links(self):
        for bad in ("[S99](sources.md#s99)", "[S01](sources.md#s03)", "[S01](нет)", ""):
            with self.subTest(bad=bad):
                self.write("report.md", REPORT.replace("[S01](sources.md#s01)", bad, 1))
                self.cli("check", error="строка")
        self.write("report.md", REPORT)
        self.write("sources.md", SOURCES.replace("## S03", "## S01"))
        self.cli("check", error="Повтор")
        self.write("sources.md", SOURCES.replace("D1 | v1 | проверен", "D1 | v1 | недоступен"))
        self.cli("check", error="недоступен")
        self.write("sources.md", SOURCES.replace("Таблица 1", ""))
        self.cli("check", error="место")

    def test_revision_requires_a_new_semantic_check(self):
        self.approved()
        for change in ("[S03](sources.md#s03)", "25 п.п.", "от прошлой партии"):
            with self.subTest(change=change):
                old = "[S01](sources.md#s01)" if change.startswith("[") else "25%"
                self.write("report.md", REPORT.replace(old, change, 1))
                self.cli("check", error="Q2 нужна сверка")
        self.write("report.md", REPORT)
        self.cli("check")

    def test_reprints_versions_and_dependencies(self):
        self.approved()
        self.assertIn("Q1.1 · ссылки 2 · группы 1 · D1", self.cli("check"))
        self.write("sources.md", SOURCES + "\n## S04\nD1 | v2 | проверен | Таблица 2\nНовая версия a.csv\n")
        plan = self.cli("plan")
        self.assertIn("Q1 ·", plan)
        self.assertNotIn("Q3 ·", plan)
        self.cli("check", error="Q1 нужна сверка")
        self.cli("review", "Q1")
        self.assertIn("Q2 ·", self.cli("plan"))
        self.cli("review", "Q2")
        self.cli("check")

    def test_changed_criterion_invalidates_dependent_review(self):
        self.approved()
        self.write("brief.md", BRIEF.replace("Найти объёмы", "Найти объёмы с разбивкой"))
        self.cli("review", "Q2", error="основания")
        self.cli("review", "Q1")
        self.cli("check", error="Q2 нужна сверка")

    def test_change_in_scope_and_finished_session(self):
        self.approved()
        self.assertNotIn("diff", self.cli("plan"))
        self.cli("start")
        self.write("brief.md", BRIEF.replace("# Бриф", "# Бриф\n## Границы и критерии\nТолько за июнь"))
        plan = self.cli("plan")
        self.assertIn("Q1 ·", plan)
        self.assertIn("Q3 ·", plan)
        self.cli("check", error="Q1 нужна сверка")

    def test_initial_diff(self):
        self.folder /= "first"
        self.cli("start")
        self.write("brief.md", BRIEF)
        self.assertIn("+| Q1 | Найти объёмы", self.cli("diff"))

    def test_scoped_edit_preserves_user_notes(self):
        self.approved()
        self.cli("start")
        revised = REPORT.replace("первой партии 25%", "первой партии равна 25%")
        self.write("report.md", revised)
        self.cli("review", "Q2")
        self.cli("check", "--only", "Q2")
        self.write("report.md", revised.replace("Заметка читателя.", ""))
        self.assertIn("-Заметка читателя.", self.cli("diff"))
        self.cli("check", "--finish", "--only", "Q2", error="за границами")
        self.write("report.md", revised)
        self.cli("check", "--finish", "--only", "Q2")
        self.assertFalse((self.folder / ".before.json").exists())
        self.assertIn("Заметка читателя.", self.read(".previous.json"))

    def test_saved_note_and_ids(self):
        self.write("brief.md", BRIEF + "\nОговорка <!-- keep -->\n")
        self.cli("start")
        self.write("brief.md", BRIEF)
        self.cli("review", "Q1", error="защищённая")
        self.write("brief.md", BRIEF.replace("Q3", "Q4") + "\nОговорка <!-- keep -->\n")
        self.write("report.md", REPORT.replace("Q3", "Q4"))
        self.cli("review", "Q1", error="Потеряны ID Q3")
        self.write("sources.md", SOURCES.replace("S02", "S04"))
        self.write("report.md", REPORT.replace("[S02](sources.md#s02)", "[S04](sources.md#s04)"))
        self.cli("start")
        self.write("brief.md", BRIEF + "\nОговорка <!-- keep -->\n")
        self.cli("review", "Q1", error="Потеряны ID S02")

    def test_math_operations_and_precision(self):
        cases = [
            ("−3 п.п.", "100*(7/100-10/100) = -3.00 п.п."),
            ("+25,00%", "100/4 = 25 %"),
            ("-3,13 п.п.", "100*(31/64-33/64) = -3.13 п.п."),
            ("3,13%", "100/32 = 3.13 %"),
            ("1,5 м", "(1 + 2)/2 = 1.5 м"),
            ("40%", "100*(10-6)/10 = 40 %"),
        ]
        for visible, expression in cases:
            with self.subTest(expression=expression):
                self.write("report.md", REPORT.replace("даёт 25%", f"даёт {visible}")
                           .replace("100*20/80 = 25 %", expression))
                self.cli("review", "Q1", "Q2")

    def test_math_rejects_bad_inputs_and_unmatched_results(self):
        for expr in ("100*19/80 = 25 %", "100/0 = 25 %", "25 = 25 п.п.", "2**4 = 25 %",
                     "25 = 25", "abs(-25) = 25 %", "25 = 25 % лишнее", "25 // 1 = 25 %"):
            with self.subTest(expression=expr):
                self.write("report.md", REPORT.replace("100*20/80 = 25 %", expr))
                self.cli("check", error="строка")
        for shown in ("125%", "-25%", "0,25%"):
            with self.subTest(shown=shown):
                self.write("report.md", REPORT.replace("даёт 25%", f"даёт {shown}"))
                self.cli("check", error="нет результата")

    def test_rounding_does_not_invent_precision(self):
        self.write("report.md", REPORT.replace("даёт 25%", "даёт 25,00%")
                   .replace("100*20/80 = 25 %", "25.4 = 25 %"))
        self.cli("check", error="нет результата")

    def test_planner_recovers_when_previous_source_becomes_unavailable(self):
        self.approved()
        self.write("sources.md", SOURCES.replace("D1 | v1 | проверен", "D1 | v1 | недоступен"))
        self.write("brief.md", BRIEF.replace("готово | 0 | S01 | -",
                                             "сбой | 1 | Ошибка чтения | Открыть архив", 1))
        self.assertIn("Открыть архив", self.cli("plan"))
        self.cli("check", error="недоступен")

    def test_malformed_calculation_not_silently_removed(self):
        self.write("report.md", REPORT.replace("<!-- calc ", "<!--calc "))
        self.cli("review", "Q1", "Q2", error="формула")
