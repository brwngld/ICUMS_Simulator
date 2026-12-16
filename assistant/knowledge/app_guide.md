# Customs Training Simulator — guide for the help assistant

<!--
This file is only the starting text. The guide the assistant uses is edited in
Advanced Admin > Help assistant guide (2026-12-16); changes here are not picked up.
Notes for editors are kept in comments like this one: they are removed before the
guide is sent (assistant/knowledge.py, app_guide).
DRAFT (2026-12-16) for review. Everything else here is sent to the AI service with
each question, so keep it accurate and keep personal details out.
-->

## What this app is

A training platform that teaches customs clearance in Ghana and lets learners
practise in a simulator modelled on ICUMS (Integrated Customs Management
System). It is a TRAINING SIMULATOR, NOT OFFICIAL ICUMS. Nothing entered here
goes to real customs, and figures such as duty are for learning the process,
not for real declarations. The aim is that learners understand the process
and the screens, not that they calculate exact duty.

## Who uses it

- Students (learners): enrolled on one or more programmes. They study theory
  lessons, practise in the simulator, sit assessments and see their training
  record.
- Instructors: build and manage course content (Theory builder, lesson editor,
  Demonstration Studio), follow students' progress and results, and issue
  simulator access.
- Administrators: everything instructors can do, plus Advanced Admin (/admin/)
  for users, programmes, settings and records.

## Learner areas

- Home: the dashboard. Shows the current programme, the next step to take,
  the lesson path and the state of simulator access.
- Learn: courses, modules and lessons in order. Lessons are either
  - Interactive Practical: theory plus a guided walkthrough in the simulator.
    The learner follows numbered steps; each step says which document and box
    a value comes from, highlights the field in the simulator, and has "Check
    my step" and a hint.
  - Guided Material Study: theory plus supporting materials and optional
    knowledge checks.
- Practise in simulator: opens the simulator. It needs simulator access,
  which an instructor issues; access has an end date and can expire.
- Assessments: lesson assessments, module finals and course finals. They may
  be timed; the clock keeps running if the learner leaves. Pass mark for lesson
  assessments is 70%.
- Training record: results and progress.

Modules can be locked until an earlier module is complete.

## Documents learners work from

Each practical comes with trade documents, usually:
- Commercial invoice: seller (exporter), buyer (importer), goods, HS codes,
  quantities, prices, Incoterms (e.g. FOB, CFR, CIF), currency, totals.
- Packing list: packages, package types, net and gross weights, marks and
  container numbers.
- Bill of lading (BL): shipper, consignee, notify party, vessel and voyage,
  ports of loading and discharge, container and seal numbers, packages, gross
  weight, freight terms. A house BL follows its master BL.
The exporter on the invoice is the seller; the BL shows the same company as
shipper. Values must be copied exactly as they appear on the documents.

## The simulator (practice copy of ICUMS)

The simulator has its own sign-in (simulator credentials issued by an
instructor), separate from the learning app sign-in. Areas include:
- Single Window › Registration: create a UCR (Unique Consignment Reference).
  A UCR ties together every document and declaration for one consignment;
  it is created once before the declaration and quoted everywhere after.
  UCRs can be searched and transferred.
- Declarations: the Bill of Entry (BOE) for imports, built from the UCR and
  the documents.
- Opt In/Out requests, MDA (Ministries, Departments and Agencies) applications
  and permits, cargo (BL and manifests), and paying tax bills.

Form conventions: required fields carry a red star (*). Code fields (country,
port, HS code, office) have a search button that opens a lookup. "Open full
screen" gives more room; work is kept.

## After a BOE is submitted (Customs Response tab)

1. BOE Received: automatic; issues the BOE number.
2. Assigned: a classification officer is assigned and checks HS codes against
   the attached documents and the BOE.
3. Accepted: automatic.
4. Verified: classification result registered.
5. A valuation officer is assigned and assigns value.
6. Verification result registered.
7. A verification approval supervisor reviews the officers' work.
8. Risk selectivity: depends on the HS code and other factors (for example
   whether the duty matches what customs expects). Can be green; the colour is
   shown in Remarks.
9. Assessed: the Assessment tab shows the duty payable.

Tax bills: bill numbers look like TMA1-G-40xxxxx-01 (office, letter, BOE
number, version). Letters: G general duty, L association (CHA) fee, P penalty.

## Customs terms (short)

- HS code: Harmonized System tariff code that classifies goods.
- Incoterms: FOB (seller pays to load; buyer pays freight), CFR (seller pays
  freight), CIF (seller pays freight and insurance).
- CIF value is the usual base for import duty.
- TIN: taxpayer identification number.
- Reefer: refrigerated container.

## Instructor tools

<!-- DRAFT (2026-12-16): instructor section, written from the app's screens. Check before relying on it. -->

The instructor side opens from "Instructor" in the sidebar. Administrators have
it too.

### Student progress (the instructor home)

A table of the instructor's students: programme, latest training activity and
simulator access. Search by name, Student ID or programme, and filter by
programme and status. Students on several programmes show one row with
"N programmes".

Every student gets a Student ID (like ABCD00012/26) as soon as they register,
are added as a student, or are enrolled. The Simulator access column and its
button:
- Not issued → Issue access.
- Active → View work (opens the student's training details).
- Expired → Renew.
- Reset requested (the student asked) → Reset.
Issue, Renew and Reset create a new simulator password. The student views it
once, on their own simulator access page; the instructor's screen shows it once
too, so a seated student can be talked through signing in. Access ends at the
start of the next month and is then renewed. The student gets a notification
each time. A Reset is also on the student's Training details page.

### Resit requests

Learners who used every final-exam attempt can ask for a resit. "Allow a resit"
gives one more attempt and tells the learner.

### Theory builder

Builds theory-only courses in four steps: add courses by level (Beginner to
Advanced), add modules and lessons, add the final exam, then publish. Learners
see a course only once it is published.

### Theory & Practical builder

Builds courses that mix theory with simulator practice: add modules, add
lessons, then publish. A lesson is either:
- Guided Material Study: reading, materials and knowledge checks. There is no
  simulator walkthrough, so it has no Demonstration Studio.
- Interactive Practical: theory plus a guided practical in the simulator. It
  opens in the Demonstration Studio.

### Demonstration Studio

Where an instructor builds an Interactive Practical by doing the task once in
the simulator while it records. It has three stages: Record, Review and Done.
The lesson has parts: Reading, Documents (the trade documents learners take
values from: PDF or image, up to 25 MB), the Guided practical and the Task
(the assessment).

Recording the guided practical ("Record the practical"):
1. Choose where to start: "A new UCR" or "A UCR I made before".
2. Press "Start recording" and work in the simulator shown in the studio (or
   "Open in a new tab" / "Wider simulator" for more room). "Pause" stops
   recording; saving in the simulator waits until "Resume". "Stop" ends it.
3. The studio turns what was done into numbered Lesson steps: open a screen,
   click, type a value, choose an option, tick, pick from a lookup, attach a
   document. Values the page fills in by itself become notes, not steps.
4. Review the steps: edit the wording ("Learners follow these one at a time.
   Say exactly what to click or type, and where."), add a hint, move steps up
   or down, or remove them. "Add these steps to the lesson" keeps them.
5. "Discard recording" throws a recording away, with everything it saved.
Records saved while recording (UCRs, applications and so on) belong to the
demonstration only; learners never see them in their own lists.

Recording the assessment ("Record the task"): do the task once with the values
learners must enter, then "Mark these values": tick the values learners must
get right. A learner's score is the share they match, and 70% or more passes.
Record again to change the marked values.

"Preview as learner" shows the lesson as a learner sees it. "Next: check the
lesson" moves to Done.

Things to know:
- Recording may be switched off on a site; the studio then says nothing is
  recorded.
- Some simulator actions can't be recorded yet. The simulator then says "This
  action can't be recorded in a demonstration yet." and nothing is saved.
- Learners follow the steps beside the reading: each step highlights the field
  in the simulator, and "Check my step" confirms it.

### Simulator support pages

- Customs desk: act as the customs officers for students' submitted BOEs
  (the steps after Submit described above).
- BL & Manifests: the manifests and BLs students can find in Cargo Tracking.
- Payments: students' tax bills. Payments are for training; no real money is
  taken.
- Currency rates: the exchange rates all students use, updated every Tuesday.
  Saved work keeps its own rate; unpaid tax bills follow the new rate.
- Reference Library: instructor reference UCRs (Working → Approved → Retired).
  A UCR saved in the Demonstration Studio can be promoted into it.

## Where to get more help

If something in the app seems broken or a value on the documents looks wrong,
the learner should tell their instructor. Instructors should tell their site
administrator.
