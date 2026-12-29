# Implementation Status

## Verified on 29 December 2026

Django's system check reports no issues, there are no ungenerated model changes, and the automated suite gives 1,834 passed and 1 skipped.

The phase sections below describe what each phase delivered, corrected where later work changed it. Work since September 2026 has its own sections near the end.

## Where things stand

| Area | State |
|---|---|
| Theory courses, tests and resits | Working |
| Practical simulator, UCR to BOE payment | Working; the exceptions are under [Not built yet](#not-built-yet) |
| Guided practicals and demonstration studio | Working; a fresh recording from UCR to payment is the next check |
| Instructor tools, including the customs desk | Working |
| Logistics course content | 15 modules and 60 lessons loaded; programme still a draft |
| Customs course content | Written as documents, not loaded; modules 1–12 rewritten in December 2026, modules 13–15 still the November drafts |
| Hosting | The VPS still uses SQLite. Moving it to PostgreSQL is planned; the settings and migration guide are in the repository |

## Phase 1 foundation

- Django 5.2 LTS project on Python 3.12
- Custom UUID-based user model established in the first migration
- Student, Instructor, and Administrator groups created by data migration
- Multiple roles per user
- PostgreSQL configuration for local and hosted use, with SQLite still supported and used in memory by the tests
- Separate local, test, and production settings
- Authentication, authorization baseline, CSRF protection, and security headers
- Persistent training-simulator notice
- Append-only audit-event model with login, logout, and disclaimer-acceptance events
- Secured Django Admin foundation
- Git repository and dependency records
- Local setup documentation

- Production-style same-computer serving through Waitress and WhiteNoise
- Loopback-only binding to prevent accidental network exposure

## Phase 2 theory vertical slice

- Versioned programmes and enrolments
- Versioned, auditable simulator disclaimer acceptance
- Ordered, published theory modules and lessons
- Structured lesson content blocks and linked remediation resources
- Student dashboard and learning roadmap
- Sequential prerequisite support
- Saved lesson completion
- Block-by-block lesson navigation and saved position
- Embedded knowledge checks with immediate explanatory feedback and append-only responses
- Versioned objective questions and answer options
- Module and final-theory assessment types, with an optional time limit (added December 2026)
- Programme-level assessment authorization
- Assessment locking until all published module lessons are complete
- Append-only numbered attempts and individual responses
- Question sets frozen when an assessment attempt begins
- Optional randomized question ordering retained in the frozen attempt
- Configurable maximum-attempt policy
- Elapsed-time recording that is excluded from scoring; a timed sitting is submitted when its time runs out
- Automatic pass/fail evaluation and module completion
- Remediation-resource display for incorrect responses
- Final-theory examination locked until all published modules are complete
- Successful final-theory examination unlocks simulator orientation
- Recorded orientation completion
- Purpose-built instructor progress and attempt-review screens
- Published lesson, module, question-version, and assessment records protected from editing through Django Admin
- Django Admin content management
- Repeatable fictional demonstration-content command

## Phase 2 refinements still available

- Multiple-answer and manually reviewed short-response questions
- Rich instructor feedback and remediation-assignment forms
- More detailed student profile/onboarding fields once requirements are confirmed
- Publishing the Logistics and Customs programmes to replace fictional placeholder content

## Next steps

1. Record one full demonstration from UCR to payment in the demonstration studio, and fix what it shows.
2. Build Post Entry, recordable in the studio from the start.
3. Finish rewriting customs modules 13–15, then load the customs course and publish both programmes.

Subject-matter-expert validation of the adapted layouts and customs rules is still outstanding.

## Phase 3 practical engine

- Versioned scenarios with draft, published, and retired states
- Beginner, Intermediate, Advanced, and Competency assistance modes
- Conceptual, verified, adapted, and TBC reference-status labels
- Declarative scenario states, conditions, effects, and actions without executable authored code
- Exactly one initial state per scenario version
- Fictitious structured documents with learner-visible and evaluator-only data separation
- Orientation-gated access to practical training
- Save/resume through persistent in-progress attempts
- Validated state transitions and rejection of out-of-sequence actions
- Conditional parallel actions alongside the main workflow
- Append-only action evidence with before/after states
- Recorded hint usage and mode-based hint restrictions
- Automatic completion on a terminal state
- Read-only attempt, action, and assistance evidence in Django Admin
- Practical-attempt visibility in the instructor student view
- Repeatable fictional guided Import scenario seed command
- End-to-end automated gate-out test including parallel shipping-line work
- First screenshot-informed practical workspace shell with deliberately different simulator branding and colours
- Responsive left navigation, tracking area, service shortcuts, reference panels, fictional rates, notices, and activity chart
- Simulator access through a separate credential that an instructor issues, valid until the 1st of the next month

## Phase 3 limitations

- The seeded Import workflow is illustrative, not an authoritative customs rule.
- The practical layout is conceptual and not yet structurally validated against real ICUMS references.
- Practical attempt limits are configurable; more detailed restart/abandonment policies remain future work.
- Practical screen structure remains conceptual.

## Phase 4 practical evaluation

- Versioned scenario-specific rubrics and ordered competency criteria
- Accuracy, document review, procedure, decision-making, correction, assistance, and completion dimensions
- Declarative completion, required-action, state-flag, and assistance-limit rules
- Configurable points, mandatory criteria, and pass threshold
- Automatic evaluation when a scenario reaches its terminal state
- Criterion-level evidence, score, result, and learner-facing feedback
- Strength/weakness presentation through passed and unmet criteria
- Informational elapsed time explicitly excluded from scoring
- Remediation links to theory resources and alternative scenario versions
- Demonstration-rubric warning to prevent provisional policy becoming official
- Instructor feedback with student-visible and private-note options
- Audited instructor pass/fail revisions that preserve the original system outcome
- Practical Practice, Module Assessment, and Competency Assessment classifications
- Competency-mode validation and configurable practical attempt limits
- Student result view and instructor evaluation access

## Phase 4 decisions still TBC

- Approved practical criteria, weights, pass percentage, and mandatory failures
- Whether particular uses of assistance affect a formal competency decision
- Approved remediation mappings
- Which practical assessments require instructor approval
- Exact competency-report language and sign-off requirements

## Phase 5 completion and operational readiness

- Browser-based student creation and enrolment through Django Admin
- Automatic Student-role assignment and recorded enrolling administrator
- Separate conceptual Import competency scenario that cannot show hints
- Programme-level completion policy with a future instructor-approval switch
- Completion gated by orientation, passed final theory, and passed competency practical
- Immutable theory/practical evidence and policy snapshots on the completion record
- Idempotent certificate generation with unique certificate numbers
- Clearly labelled simulator-training certificate and printable browser view
- Student dashboard link to the training record and certificate
- Instructor approval service, screen action, and audit event when policy requires it
- Read-only completion and certificate records in Django Admin
- Local SQLite database and uploaded-media ZIP backup command (SQLite only; kept for the VPS until it moves to PostgreSQL)
- Explicit-confirmation restore command with a pre-restore database safety copy
- Production-style loopback serving through Waitress with collected static assets served by WhiteNoise
- Automated semantic checks for language, main landmark, one primary heading, labelled login controls, and a keyboard skip link
- Visible keyboard focus styling for links, buttons, inputs, selects, text areas, and programmatic focus targets

## Phase 5 decisions still TBC

- Certificate wording, signatures, and verification method
- Whether instructor approval should be enabled for the first production cohort
- Retention, revocation, and re-issue policies
- Formal assisted-technology acceptance testing on deployment hardware

## Reference-informed practical workspace (September 2026)

- Practical workspace shell built from product-owner reference screenshots with simulator branding, logged-in top navigation, cargo-service areas, and reference panels (tracked screen by screen in the practical reference log)
- Training stakeholder registry with fictional TIN/NID lookup and training service-provider enrolment including declarant details
- UCR declarations with free-zone regimes, derived declarations, document attachments, optional UCR numbering with renumbered sequences, a draft-expiry management command, and backend-backed UCR lookup
- Consignment application covering exporter, consignee, notification, and warehouse parties with a dedicated item-entry form
- Item entry with HS code and description lookup over the seeded Ghana tariff, goods state, quantities, packages, origin, weights, currency and FOB values inherited from the invoice tab, remarks, and automatic NCY values in GHS
- Ghana HS-code reference extracted from the supplied tariff PDF and extended with the 2024 tariff update (6,137 codes), seeded by data migration, with partial code and case-insensitive description search, 2-digit, 4-digit, and 10-digit views, and pagination
- Admin-managed port codes
- MDA application workflow with seeded core agencies, agency processes, and consignment-linked MDA requests
- Bill of lading and commercial document editors with structured cargo items and document lines, and generated sample PDF documents
- Responsive sidebar collapse below 64rem so the practical workspace keeps its full available width on half-screen windows

## Added October to December 2026

### Theory

- Redesigned Theory builder: a course has its own level, and its modules pick from the levels it covers
- One-page lesson editor, student preview, and publishing from the course page
- Lesson quizzes give feedback only
- Module tests draw up to 12 questions and final exams up to 20, with attempt limits and a resit request the instructor can allow
- Publishing changes moves learners onto the new version

### Practical simulator

- BOE declaration with its Invoice, Item, Documents, Tax and Summary tabs, a printout, and code and port searches
- BOE numbers by regime, month and year; exchange rates that follow the rate in force until payment
- CL. Plan checks against cargo tracking, for PMD and DPM
- Nine-step customs processing shown on the Customs Response tab, then assessment, Accept or Object, tax bills and payment
- Simple amendment and cancellation request
- Cargo tracking for students, fed by the instructor's BL and manifest records
- Opt In/Out requests with bills and payment; GSA and FDA applications
- Interface for the DTRD upfront VAT application, including Create Application By BOE Info

### Guided practicals and demonstration studio

- Theory & Practical courses with interactive practicals, guided material study, lesson assessments and finals
- Recording of an instructor's work in the simulator, converted into guide steps the instructor can edit
- Recording of the actions after Submit, and of Clone, Amend, Delete and copy
- Common errors: when a known simulator message appears, the guide explains it; instructors keep the list

### Instructor and account tools

- Student list, profiles, enrolment withdrawal, simulator access, and student removal
- Customs desk for processing BOEs, with classification and valuation, correction queries and replies to objections
- Payments, currency rates (manual or automatic), and BL and manifests
- Student IDs, notifications, and sign-out after 30 idle minutes

### Whole application

- Clear Desk design across the learner, instructor and simulator pages, with a dark theme
- Help assistant for students, instructors and administrators; the service and model are chosen in Advanced Admin
- Public homepage with robots.txt and sitemap

## Not built yet

- Post Entry: the search pages exist, the process does not
- Removing upfront VAT through a post entry once a DTRD application is approved
- UCL (uncleared cargo) release request
- Vehicle values worked out from HDV, discount and depreciation
- CL. Plan flow when the final destination is MPS
- Interest charge and State Warehouse Rent bills
- Document packs for guided lessons; other open studio items are in the [demonstration guide plan](demonstration-guide-plan.md)
- A backup command for PostgreSQL, needed once the VPS moves to it

## Current practical limitations

- All practical records, reference data, and documents are fictional; no real ICUMS connection, submission, or payment exists.
- Direct delivery, service request, exporter registration, master application, FCIE, letter of commitment, UCR transfer and the cargo reference pages (BOE status and vessel schedule among them) are screens only: they do not save or find records.
- Practical screen structure consists of deliberately adapted references awaiting subject-matter-expert validation before any claim of structural fidelity to the real system.
