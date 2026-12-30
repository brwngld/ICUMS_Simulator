# Course import and export

How to move the two theory courses from this computer to another copy of the
app, such as the live server.

| Course | Exact course name | Import loads it from |
|---|---|---|
| Customs | `Customs Clearance and Compliance` | the files in `curriculum/customs/drafts/` |
| Logistics | `Logistics and Supply Chain Management` | `curriculum/logistics-course.json` |

Each import brings the whole course: 15 modules, 60 lessons, their practice
questions, the 15 module tests and the final exam (60 questions for customs,
105 for logistics).

An import never publishes anything, and never touches user accounts or student
work. If anything goes wrong, nothing is saved.

## Quick reference

Run these in PowerShell from the project folder.

| Command | What it does |
|---|---|
| `.\.venv\Scripts\python.exe manage.py export_curriculum logistics` | Saves the logistics course to its file |
| `.\.venv\Scripts\python.exe manage.py import_curriculum logistics --dry-run` | Checks the logistics import, saves nothing |
| `.\.venv\Scripts\python.exe manage.py import_curriculum logistics` | Loads the logistics course |
| `.\.venv\Scripts\python.exe manage.py import_curriculum customs --dry-run` | Checks the customs import, saves nothing |
| `.\.venv\Scripts\python.exe manage.py import_curriculum customs` | Loads the customs course |

## 1. After editing a course

**Logistics:** the Theory Builder on this computer holds the final text. After
editing the course there, export it again:

```powershell
.\.venv\Scripts\python.exe manage.py export_curriculum logistics
```

This replaces `curriculum/logistics-course.json` with the newest edition of the
course. Commit and push that file so the other computer can get it.

**Customs:** there is no export. The import reads the files in
`curriculum/customs/drafts/`, so a change made only in the Theory Builder does
**not** reach the other computer. Make the same change in those files, then
commit and push.

## 2. Import a course

Do this on the computer that needs the course. An import can't be undone with a
command, so back up the database first if it holds real accounts.

1. In the Theory Builder, click **+ New course**. Type the exact name from the
   table at the top and set **Level** to **Advanced**. Don't add any modules.
2. Check the import first. This saves nothing:

   ```powershell
   .\.venv\Scripts\python.exe manage.py import_curriculum logistics --dry-run
   ```

3. If it ends with "Dry run: nothing was saved.", import it:

   ```powershell
   .\.venv\Scripts\python.exe manage.py import_curriculum logistics
   ```

For customs, type `customs` instead of `logistics`.

## 3. Finish by hand

- Upload the course picture. Imports don't carry pictures or uploaded files;
  the logistics export lists anything it had to leave out.
- Read through the course, then publish it from the Theory Builder.

## On the live server

Get the latest code onto the server first, following the "Day-2 operations" and
"Deploying new code" steps in [Local development](local-development.md). Create
the empty courses in the live site's Theory Builder (step 1 above), then check
both imports. Each can take a few minutes and shows nothing while it works:

```bash
cd ~/ICUMS_Simulator
.venv/bin/python manage.py import_curriculum customs --dry-run
.venv/bin/python manage.py import_curriculum logistics --dry-run
```

If both checks pass:

```bash
.venv/bin/python manage.py import_curriculum customs
.venv/bin/python manage.py import_curriculum logistics
```

`manage.py` reads the server's settings from `.env` by itself. Don't load `.env`
into the terminal with `source`: a password with symbols such as `&` or `$`
would be printed on the screen. If the server is moving to PostgreSQL, finish the move first
so the courses go into the new database.

## If it stops with a message

| Message | What to do |
|---|---|
| Expected one draft of "…" but found 0 | Create the draft course first, and check the name is exact. A published course doesn't count as a draft. |
| The draft of "…" already has modules | The import only fills an empty draft, so it can't overwrite work. The course may already be imported. |
| The course does not offer the level "…" | Set the course's level to Advanced. |

`import_curriculum logistics-final` is an older command that adds 60 final exam
questions to a logistics course that already has its modules. You don't need it
after `import_curriculum logistics`, which brings all 105.
