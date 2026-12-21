"""Does search find the right page? Run: python -m tests.check_search  (needs a loaded knowledge base)"""
import sys
import time

from app import config
from app.retrieval import Retriever
from app.store import Store

# question, text that must reach the model ("page part::text" also checks which page it came from)
CASES = [
    ("What is the phone number and address of the college?", "Aziz Nagar Gate, C.B. Post"),
    ("How do I contact the college?", "73 73 637 637"),
    ("Who is the principal of VJIT?", "Srujana"),
    ("Who is the director of training and placement?", "Venkatachalam"),
    ("Which B.Tech branches are offered?", "Computer Science & Engineering (Data Science)"),
    ("what courses are available", "Computer Science & Engineering (Data Science)"),
    ("Tell me about hostel facilities", "Boys Hostel"),
    ("What time do the college buses leave campus?", "4:00 pm"),
    ("How many books does the library have?", "55,385"),
    ("B.Tech R-25 attendance requirement", "r25-b.tech::75% of aggregate attendance"),
    ("What is the minimum attendance for B.Tech under R-25?", "r25-b.tech::75% of aggregate attendance"),
    ("MBA R-25 attendance", "r25-mba::75%"),
    ("What is the minimum attendance required under R-25 regulations?", "r25-b.tech::75% of aggregate attendance"),
    ("Where can I find the R-25 regulations?", "r25-b.tech-regulations.pdf"),
    ("Which companies recruited 2027 batch students recently?", "Axis Energy"),
    ("What is the revaluation fee?", "rc-rv-notification::Rs.500/- per Subject"),
    ("How much does recounting cost?", "rc-rv-notification::Rs.200/- per Subject"),
    ("Can I apply for revaluation after one month of results?", "regulations::within 2 weeks"),
    ("Can I apply for recounting 10 days after results?", "regulations::within 2 weeks"),
    ("latest placement news", "Axis Energy"),
    ("Who is the head of the CSE department?", "Aruna Kumari"),
    ("Who is the head of the civil department?", "Sudharsan"),
    ("What clubs are there?", "Photography Club"),
    ("transport fee", "38,000"),
    ("How do I apply under management quota?", "management-admissions"),
    ("CSE intake", "240"),
    ("What is the B.Tech tuition fee?", "notice.pdf::Balance of tuition fees"),
    ("How much tuition do I have to pay for 2026-27?", "notice.pdf::Balance of tuition fees"),
    ("tuition fee", "notice.pdf::Balance of tuition fees"),
    ("tuition fee for 2026-27", "1,42,000"),
    ("When is the summer vacation for first year R25 students?", "04.05.2026 | 23.05.2026"),
    ("When are the end semester exams for B.Tech first year 2025-26?", "29.12.2025"),
    ("III B.Tech supplementary exam fee November 2025", "Rs.1450"),
    ("III B.Tech II semester June 2025 timetable CSE data science", "Information Security"),
    # Read by eye from the original scans
    ("II B.Tech II semester regular exams June 2025 timetable for ECE", "time-table-ii-iir22::Linear IC Applications"),
    ("2nd year 2nd sem CSE exam timetable June 2025", "time-table-ii-iir22::Operating Systems"),
    ("MBA first semester supplementary exam dates August 2025 R22", "time-table-mba-i-sem::Financial Reporting & Analysis"),
    ("When was the Deep Learning mid-1 exam for IV year CSE AI&ML in September 2025?", "time-table-iv-ir22::Nature Inspired Computing"),
    ("IV B.Tech I semester mid-1 September 2025 timetable for mechanical", "time-table-iv-ir22::Automobile Engineering"),
    ("M.Tech R23 second semester embedded systems exam timetable August 2025", "ii-sem-regular::ARM Microcontrollers"),
    ("III year mid 1 September 2025 timetable", "time-table-iii-ir22::"),
]

def matches(passage, want):
    page, _, text = want.rpartition("::")
    return page in passage["url"] and text.lower() in (passage["url"] + "\n" + passage["text"]).lower()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    search, good, start = Retriever(Store(config.VECTOR_DB_PATH)).search, 0, time.time()
    for question, want in CASES:
        _, found = search(question)
        place = next((i for i, p in enumerate(found, 1) if matches(p, want)), None)
        good += place is not None
        if place is None:
            print(f"MISS  {question} (wanted {want!r})\n      got: " + ", ".join(p["url"][20:80] for p in found))
    print(f"{good}/{len(CASES)} found, {(time.time() - start) / len(CASES):.2f}s per search")
