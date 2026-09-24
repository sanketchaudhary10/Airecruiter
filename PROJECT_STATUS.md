# Candidate Sourcing & Matching: Project Status
_Updated: 2026-09-24 · Lead: you · Team: kaustubh, Sanket · **Phase: Research**_

## Problem
Recruiters give us a role (title, JD, skills). We **source** matching candidates from the web (LinkedIn first), then **match** them to the JD with AI. Part 1 is sourcing. Part 2 is matching, which comes later.

## Requirements
- Input: anything. That can be a job title, a full JD, skills, location, seniority, or plain free text. AI turns it into search queries.
- Output: a list of candidates (name, title, company, location, profile URL, skills, experience).
- Mixed roles (tech and non-tech).
- Profile URLs only. No emails or phones in v1.
- v1 is an API plus CSV export. No UI.

## Non-functional
- As close to free as possible. OK to spend around $20–50/mo.
- 10 users now, 100 later.
- Never use our own LinkedIn accounts (ban and legal risk).
- Stack: Python + FastAPI.

## Sourcing experiments
Everyone tests the **same 3 roles**. Score each method on the same 5 things:
**candidates found · relevant in top 20 · cost per 100 · time · data fields**.

| # | Method | Try | Owner | Status |
|---|---|---|---|---|
| A | Google X-ray (search API) | Serper, SerpAPI, Brave | | ⬜ |
| B | AI people search | Exa (free), Juicebox/PeopleGPT (trial) | | ⬜ |
| C | LinkedIn scraper APIs | Apify HarvestAPI, ScrapingDog, LinkdAPI | | ⬜ |
| D | People databases | People Data Labs (free 100/mo), Apollo (free plan), Coresignal (trial) | | ⬜ |
| E | Non-LinkedIn sources | GitHub, Wellfound, Dribbble/Behance, company team pages | | ⬜ |
| F | Manual baseline (the "gold set") | A recruiter finds the top 20 by hand on LinkedIn | | ⬜ |
| G | Browser bot (build it) | Playwright opens a real browser, searches Google/Bing and public sites, and reads results. No LinkedIn login. Watch for CAPTCHAs and blocks | | ⬜ |

## Timeline (3 weeks)
**Week 1: Research.** Pick the 3 test roles and build the manual baseline (F). Run experiments A–G and fill in the 5 scores for each. By the end of the week, pick the best 1–2 methods.

**Week 2: Build sourcing.** FastAPI skeleton. AI turns any input into search queries. Build connectors for the chosen methods. Normalize and dedupe results, save them, export to CSV.

**Week 3: Test and ship v1.** Run on about 10 real roles and compare against the baseline. Fix quality issues and track cost per search. Demo to the first 10 users. Draft the plan for Part 2 (matching).
