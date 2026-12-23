"""Render a saved review in a short-lived, headless Qt process."""
import json
import os
import sys
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QPdfWriter, QTextDocument


def timestamp(ms: int) -> str:
    minutes, seconds = divmod(ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def render(job: Path, output: Path) -> None:
    def load(file: Path) -> dict:
        return json.loads(file.read_text(encoding="utf-8"))

    task = load(job / "task.json")
    review = load(job / "result.json")
    target = task.get("review_file") or f"clip-{task.get('clip_number', 1):04d}.mp4"
    lines = ["하이라이트 검수 보고서", load(job.parent.parent / "meta.json")["name"],
             f"검수 영상: {target}   |   모델: {task.get('provider_model', '')}",
             "시간 기준: " + ("원본 방송" if target.startswith("clip-") else "선택한 합본"), ""]
    if "overall_score" in review:
        lines.extend(["최종 평가", f"{review['overall_score']}/100", review["overall_reason"], ""])
    lines.extend(["검수 요약", review["summary"]])
    for index, item in enumerate(sorted(review["highlights"], key=lambda h: -h["score"]), 1):
        lines.extend(["", f"{index}. {item['title']}",
                      f"{timestamp(item['start_ms'])} – {timestamp(item['end_ms'])}   |   추천 점수 {item['score']}/100",
                      item["reason"], "관찰 근거"])
        lines.extend(f"• {timestamp(e['time_ms'])}  [{e['source']}] {e['description']}"
                     for e in item["evidence"])
    coverage = load(job / "coverage.json") if (job / "coverage.json").exists() else None
    if coverage:
        lines.extend(["", f"대사 근거: 기존 {coverage['reused']}건 · 보완 {coverage['supplemented']}건",
                      f"보완 전사로 확인한 시간: {timestamp(coverage['checked_ms'])}"])
    if not review["highlights"]:
        insufficient = coverage and not (coverage["reused"] or coverage["supplemented"]) and not task.get("transcript")
        lines.extend(["", "대화 하이라이트 판단 근거 부족 · 인식된 대사 없음" if insufficient
                      else "추천 하이라이트: 없음"])
    application = QGuiApplication([])
    if sys.platform == "win32":
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "malgun.ttf"
        QFontDatabase.addApplicationFont(str(font))
    families = QFontDatabase.families(QFontDatabase.WritingSystem.Korean)
    if not families:
        raise RuntimeError("PDF 생성에 필요한 한글 글꼴이 없습니다.")
    writer = QPdfWriter(str(output))
    writer.setResolution(96)
    writer.setTitle("하이라이트 검수 보고서")
    document = QTextDocument()
    document.setDefaultFont(QFont("Malgun Gothic" if "Malgun Gothic" in families else families[0], 11))
    document.setPlainText("\n".join(lines))
    document.print_(writer)


if __name__ == "__main__":
    render(Path(sys.argv[1]), Path(sys.argv[2]))
