# Customs Training Simulator

> **TRAINING SIMULATOR — NOT OFFICIAL ICUMS**

Customs Training Simulator (the repository is still named ICUMS Simulator) is an educational web application for learning customs-clearance theory and practising simulated customs workflows. It does not connect to the official ICUMS platform, submit declarations, process payments, or use real transactions.

The theory courses, the practical simulator and the instructor tools are built and working. See [current implementation status](#current-implementation-status) for what is unfinished.

## Agreed V1 direction

- Built first for approximately 10 students, with settings for running locally or on a hosted server.
- Student, instructor, and administrator roles; one person may hold both instructor and administrator roles.
- Theory precedes practical training.
- Practical progression uses Beginner, Intermediate, Advanced, and independent Competency modes.
- Import is the first practical workflow, while the underlying engine remains reusable for Export, Transit, Warehouse, and future processes.
- Module tests and final exams can have a time limit, set per assessment. When time runs out, the answers given so far are submitted.
- Certificates are issued automatically after passing in V1. A policy setting can require instructor approval instead.
- Initial learning and scenario content may be loaded by a developer or administrator.
- Name shown in the application: **Customs Training Simulator**.
- Chosen domain for hosting: **customstrainingsimulator.tech**.

## Planning package

- [Architecture](docs/architecture.md)
- [Data model](docs/data-model.md)
- [Screen map](docs/screen-map.md)
- [Wireframe decisions](docs/wireframes.md)
- [Implementation plan](docs/implementation-plan.md)
- [Implementation status](docs/implementation-status.md)
- [Demonstration guide plan](docs/demonstration-guide-plan.md)
- [Local development](docs/local-development.md)
- [Course import and export](docs/course-import-export.md)
- [VPS and PostgreSQL migration](docs/VPS_POSTGRESQL_MIGRATION.md)
- [How to review the application](docs/how-to-review.md)
- [Product rules and decisions](docs/product-rules.md)
- [Deferred security and code review](docs/deferred-security-review.md)
- [Administrator manual](docs/ICUMS_Simulator_Administrator_Manual.pdf)
- [Administrator manual editable Word version](docs/ICUMS_Simulator_Administrator_Manual.docx)

## Implementation stack

- Python 3.12 and Django 5.2 LTS
- Django Unfold for the administration area
- Django templates, HTML, CSS, and focused JavaScript
- Django ORM and Django migrations
- PostgreSQL for the usual local setup and for hosting; SQLite is still supported, and the automated tests use it in memory
- Waitress and WhiteNoise for serving
- OpenAI-compatible, Anthropic or OpenRouter services for the optional help assistant
- Pytest and pytest-django for automated testing

## Current implementation status

Working today:

- **Theory:** a course builder with levels, modules and lessons; feedback-only lesson quizzes; module tests and final exams drawn at random from a question bank, with resits.
- **Practical simulator:** UCR, consignment and MDA applications, Opt In/Out, and the BOE from draft through customs processing, assessment, bills and payment, with simple amendment, cancellation and cargo tracking.
- **Guided practicals:** lessons that guide a learner through the simulator step by step and explain common errors.
- **Instructor tools:** student progress and simulator access, the customs desk, payments, BL and manifests, currency rates, and the demonstration studio, which turns a recording into guide steps.
- **Around the courses:** training records and certificates, notifications, a help assistant and a public homepage.

Not finished: Post Entry, the UCL release request, vehicle valuation, and document packs for guided lessons. The Logistics and Customs programmes are still drafts and are not published to students.

All records are fictional. Practical layouts and competency rules remain adapted references until a subject-matter expert validates them.

See [implementation status](docs/implementation-status.md) for verified capabilities and remaining work.
