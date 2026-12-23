"""Регрессии на независимых копиях. Включая конкурирующие процессы одного CLI."""

import json
import re
import subprocess
import sys

from test_research import BRIEF, REPORT, SCRIPT, SOURCES, WorkflowCase


class Originals(WorkflowCase):
    def test_change_in_bytes_without_metadata_invalidates_dependants(self):
        self.approved()
        self.cli("start")
        self.write("a.csv", self.read("a.csv").replace("20", "90"))
        plan = self.cli("plan")
        self.assertIn("отпечаток", plan)
        self.assertIn("Q1 ·", plan)
        self.assertNotIn("Q2 ·", plan)
        self.assertNotIn("Q3 ·", plan)
        self.cli("check", error="Q1 нужна сверка")
        self.cli("review", "Q1")
        self.cli("check", error="Q2 нужна сверка")

    def test_cannot_reapprove_a_missing_file(self):
        self.approved()
        (self.folder/"b.txt").unlink()
        self.assertIn("b.txt", self.cli("plan"))
        self.cli("review", "Q1", error="b.txt")
        self.write("b.txt", "")
        self.cli("review", "Q1", error="пуст")

    def test_public_page_needs_local_material(self):
        self.write("sources.md", SOURCES.replace("a.csv", "https://example.org/stats"))
        self.cli("review", "Q1", error="локальный оригинал")
        self.write("sources.md", self.read("sources.md").replace(
            "stats)", "stats) [Копия](<данные%20по%20партиям.csv#L1-L5>)"))
        self.write("данные по партиям.csv", self.read("a.csv"))
        self.approved()
        self.write("данные по партиям.csv", "Обновление")
        self.cli("check", error="Q1 нужна сверка")

    def test_origin_tracks_other_product_without_merging_unrelated_groups(self):
        self.write("sources.md", SOURCES.replace("Две партии", "\norigin = monthly, series-2\nДве партии"))
        self.approved()
        self.write("sources.md", self.read("sources.md") +
                   "\n## S04\nD5 | v2 | проверен | Таблица\norigin = monthly\n[Версия](v2.txt)\n")
        self.write("v2.txt", "Исправленный объём")
        plan = self.cli("plan")
        self.assertIn("Q1 ·", plan)
        self.assertNotIn("Q3 ·", plan)
        self.cli("check", error="Q1 нужна сверка")

    def test_copy_in_another_group_and_path_escape(self):
        self.approved()
        self.write("copy.txt", self.read("a.csv"))
        self.write("sources.md", SOURCES + "\n## S04\nD3 | v2 | проверен | Строка\n[Копия](copy.txt)")
        self.cli("check", error="Q1 нужна сверка")
        self.write("sources.md", SOURCES.replace("a.csv", "../outside.csv"))
        self.cli("review", "Q1", error="за пределами проекта")


class Coverage(WorkflowCase):
    def test_unattributed_claims_in_main_text_and_table(self):
        self.approved()
        for text in ("Число мест упало на 950 тыс.", "Спрос вырос.",
                     "| Название | Доля |\n| --- | ---: |\n| Другая партия | 88% |",
                     "### Рост на 12%"):
            with self.subTest(text=text):
                self.write("report.md", REPORT.replace("## Данные", "## Данные\n"+text))
                self.cli("check", error="метку вопроса")

    def test_navigation_and_empty_table_header_are_exempt(self):
        self.write("report.md", REPORT.replace("## Данные", "## Данные\n| Партия | Доля |\n| --- | ---: |")
                   + "\n[Бриф](brief.md) · [Реестр](sources.md)\n")
        self.approved()

    def test_units_in_short_answer_cannot_be_reapproved(self):
        self.write("report.md", REPORT.replace("25%", "25 тыс.").replace("= 25 %", "= 25 тыс."))
        self.approved()
        self.write("report.md", self.read("report.md").replace("25 тыс.", "25 млн", 1))
        self.cli("review", "Q2", error="единицу")
        self.cli("check", error="Q2 нужна сверка")

    def test_thousands_spacing_and_direction(self):
        for phrase, expression in [
            ("189 820 100 въездов", "189820100 = 189820100 въездов"),
            ("189\u00a0820\u202f100 въездов", "189820100 = 189820100 въездов"),
            ("снижение на 88,7%", "100*(33-291)/291 = -88.7 %"),
        ]:
            with self.subTest(phrase=phrase):
                self.write("report.md", REPORT.replace("даёт 25%", "даёт " + phrase)
                           .replace("100*20/80 = 25 %", expression))
                self.cli("review", "Q1", "Q2")
        self.write("report.md", self.read("report.md").replace("снижение", "увеличение"))
        self.cli("review", "Q2", error="знак")


class Edits(WorkflowCase):
    def test_automatic_protection_survives_finish_and_resume(self):
        self.approved()
        note = "\nПеред отправкой сохранить сноску клиента.\n"
        self.write("report.md", REPORT + note)
        self.cli("start")
        self.write("report.md", REPORT)
        self.cli("start")
        self.cli("check", "--finish", error="пользовательская правка")
        self.write("report.md", REPORT + note)
        self.cli("check", "--finish")
        self.cli("start")
        self.write("report.md", REPORT)
        self.cli("check", error="пользовательская правка")
        self.cli("check", "--allow-edits", "report.md", "--finish")

    def test_modified_line_and_deletion_in_all_documents(self):
        self.approved()
        self.write("sources.md", SOURCES.replace("Две партии", "Именно две партии"))
        self.write("brief.md", BRIEF + "\nКомментарий заказчика.\n")
        self.write("report.md", REPORT.replace("Заметка читателя.", ""))
        self.cli("start")
        for file in ("sources.md", "brief.md", "report.md"):
            original = self.read(file)
            self.write(file, {"sources.md":SOURCES, "brief.md":BRIEF, "report.md":REPORT}[file])
            self.cli("review", "Q1", error="пользовательская правка")
            self.write(file, original)
        self.cli("review", "Q1", "Q2", "Q3")
        self.cli("check", "--finish")

    def test_duplicate_user_lines_and_legacy_note(self):
        self.write("report.md", REPORT+"Заметка читателя.\n")
        self.cli("start")
        self.write("report.md", REPORT)
        self.cli("review", "Q1", error="пользовательская правка")


class Jobs(WorkflowCase):
    def pending(self):
        self.write("brief.md", BRIEF.replace("готово | 0 | S01 | -", "поиск | 0 | - | Найти"))

    def claim(self, key="Q1"):
        return self.cli("claim", key, "--worker", "researcher").split("--ticket ")[1].strip()

    def test_leases_expire_and_ignore_late_completions(self):
        self.pending()
        self.cli("claim", "Q2", "--worker", "x", error="зависимости")
        ticket = self.claim()
        self.cli("claim", "Q1", "--worker", "second", error="уже в работе")
        self.cli("renew", "Q1", "--ticket", ticket, "--ttl", "30")
        plan = self.cli("plan")
        self.assertIn("В работе Q1", plan)
        self.assertNotIn("Q1 · evidence_researcher", plan)
        self.assertNotIn("Q2 · research_analyst", plan)
        self.cli("check", error="задания в работе")
        jobs = json.loads(self.read(".jobs.json"))
        jobs["Q1"]["until"] = 0
        self.write(".jobs.json", json.dumps(jobs))
        plan = self.cli("plan")
        self.assertIn("Истёк срок Q1", plan)
        self.assertIn("Q1 · evidence_researcher", plan)
        second = self.claim()
        self.assertNotEqual(ticket, second)
        self.cli("release", "Q1", "--ticket", ticket, error="действующий")
        self.write("brief.md", BRIEF.replace("Q1 | готово | 0 | S01 | -", "Q1 | поиск | 0 | - | Посчитать"))
        self.assertNotIn("Q2 · research_analyst", self.cli("plan"))
        self.cli("release", "Q1", "--ticket", second)
        self.assertIn("Q2 · research_analyst", self.cli("plan"))

    def test_concurrent_claim_and_slot_management(self):
        self.pending()
        self.write("brief.md", self.read("brief.md")+"".join(
            f"| Q{k} | Выборка | анализ | - | поиск | 0 | - | Найти |\n" for k in (4,5,6)))
        calls = [subprocess.Popen([sys.executable, str(SCRIPT), "claim", str(self.folder),
                                   "Q1", "--worker", name], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for name in ("alpha", "beta")]
        results = [proc.communicate(timeout=10) for proc in calls]
        self.assertEqual(sorted(proc.returncode for proc in calls), [0,1], results)
        ticket = re.search(r"--ticket (\w+)", "".join(out for out, _ in results))[1]
        self.claim("Q4")
        self.claim("Q5")
        self.cli("claim", "Q6", "--worker", "client", error="свободных мест")
        self.assertNotIn("Q6 · research_analyst", self.cli("plan"))
        self.cli("release","Q1","--ticket",ticket)
        self.claim("Q6")


class Review(WorkflowCase):
    def make_deep(self):
        self.cli("start")
        self.write("brief.md", "<!-- depth: deep -->\n"+BRIEF)
        self.cli("review", "Q1", "Q2", "Q3")

    def get_form(self, *ids):
        form = json.loads(self.cli("packet", *ids))
        form["reviewer"] = "critical_reviewer"
        for item in form["questions"].values():
            item["counterargument"] = "Другая партия меняет базу расчёта."
            for claim in item["claims"]:
                claim["context"] = "Доли от 80 единиц, охват неизвестен."
                claim["verdict"] = "предел" if "Охват" in claim["claim"] else "подтверждено"
                for sid, support in claim["evidence"].items():
                    f = next(iter(item["files"][sid]))
                    support["file"] = f
                    support["quote"] = self.read(f).strip()
        return form

    def audit(self, form, *extra, error=None):
        self.write("feedback.json", json.dumps(form))
        self.cli("audit", "--file", str(self.folder/"feedback.json"), *extra, error=error)

    def test_quick_path_and_automatic_escalation(self):
        self.write("brief.md", BRIEF.split("| Q2")[0])
        self.write("sources.md", SOURCES.split("## S02")[0])
        self.write("report.md", "## Краткий ответ\nВсего 80 единиц. [S01](sources.md#s01) <!-- Q1 -->\n")
        self.cli("start")
        self.assertIn("Глубина quick", self.cli("plan"))
        self.cli("check", "--quick", "--finish")
        self.cli("check")
        self.cli("start")
        self.write("a.csv", "Новый выпуск")
        self.cli("check", "--quick", "--finish", error="изменился")
        self.write("brief.md", BRIEF)
        self.write("sources.md", SOURCES)
        self.write("report.md", REPORT)
        self.assertIn("Глубина standard", self.cli("plan"))
        self.cli("check", "--quick", "--finish", error="недоступна")
        self.write("brief.md", BRIEF.replace("Найти объёмы", "Разобрать расхождение оценок"))
        self.assertIn("Глубина deep", self.cli("plan"))
        self.write("brief.md", BRIEF+"| Q4 | Другой вопрос | критика | - | поиск | 0 | - | Искать |\n")
        self.assertIn("Глубина deep", self.cli("plan"))

    def test_deep_requires_separate_observations_and_exact_excerpts(self):
        self.make_deep()
        self.cli("check", "--finish", error="рецензия")
        form = self.get_form()
        form["reviewer"] = "ведущий"
        self.audit(form, error="отдельный рецензент")
        self.audit(form, "--solo", error="оговорка")
        form = self.get_form()
        form["questions"]["Q2"]["claims"].pop()
        self.audit(form, error="каждого тезиса")
        form = self.get_form()
        form["questions"]["Q1"]["claims"][0]["evidence"]["S01"]["quote"] = "Нет такой строки"
        self.audit(form, error="цитата не найдена")
        self.audit(self.get_form())
        self.cli("check", "--finish")

    def test_revision_invalidates_review_and_dependent_verdict(self):
        self.make_deep()
        form = self.get_form()
        self.audit(form)
        self.write("report.md", REPORT.replace("Из 80", "Из всех 80"))
        self.cli("review", "Q1", "Q2")
        self.audit(form, error="версия изменилась")
        self.audit(self.get_form("Q1"))
        self.cli("check", error="Q2 рецензия устарела")
        self.audit(self.get_form("Q2"))
        self.cli("check")
        self.write("a.csv", "Изменённые данные")
        self.cli("review", "Q1", "Q2")
        self.cli("check", error="рецензия устарела")

    def test_objection_blocks_lead_and_solo_override(self):
        self.make_deep()
        form = self.get_form()
        form["questions"]["Q2"]["claims"][0]["verdict"] = "возражение"
        self.audit(form, error="Возражения сохранены")
        self.cli("review", "Q2")
        self.cli("check", error="есть возражение")
        self.write("report.md", REPORT.replace("Доля первой", "Независимая рецензия недоступна. Доля первой"))
        self.cli("review", "Q2")
        form = self.get_form("Q2")
        form["reviewer"] = "ведущий"
        self.audit(form, "--solo", error="требует независимой перепроверки")
        self.audit(self.get_form("Q2"))
        self.cli("check", "--finish")

    def test_solo_must_be_disclosed_at_delivery(self):
        self.write("report.md", REPORT.replace("Доля первой", "Независимая рецензия недоступна. Доля первой"))
        self.make_deep()
        form = self.get_form()
        form["reviewer"] = "ведущий"
        self.audit(form, "--solo")
        self.write("report.md", REPORT)
        self.cli("review", "Q2")
        self.cli("check", error="восстановите оговорку")
        self.write("report.md", REPORT.replace("Доля первой", "Независимая рецензия недоступна. Доля первой"))
        self.cli("review", "Q2")
        self.assertIn("самопроверка", self.cli("check", "--finish"))

    def test_signed_change_and_value_must_match_text(self):
        self.write("a.csv", "Оценка выросла на +80 тыс. единиц")
        self.write("report.md", REPORT.replace("Из 80 единиц", "Из −80 тыс. единиц"))
        self.make_deep()
        self.audit(self.get_form(), error="знак")
        self.write("report.md", REPORT.replace("Из 80 единиц", "Из 78 тыс. единиц"))
        self.audit(self.get_form(), error="не найдена")

    def test_compare_claim_units_to_original_not_only_calculations(self):
        self.write("a.csv", "В партии 80 тыс. единиц")
        self.write("report.md", REPORT.replace("Из 80 единиц", "Из 80 млн единиц"))
        self.make_deep()
        self.audit(self.get_form(), error="единицу")
