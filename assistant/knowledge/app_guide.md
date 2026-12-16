# ICUMS Training Simulator — guide for the help assistant

DRAFT (2026-12-16) for Bernard to review. Everything here is sent to the AI
service with each question, so keep it accurate and keep personal details out.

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

## Where to get more help

If something in the app seems broken or a value on the documents looks wrong,
the learner should tell their instructor.
