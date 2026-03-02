# 🥞 Project Pancake: User Guide
**Clinical Logic Validator & Synthetic Data Generator**

Project Pancake is a formal methods tool designed for clinical informatics. It uses the **Z3 Theorem Prover** (Satisfiability Modulo Theories) to transform medical rules into mathematical constraints. This allows you to "prove" the consistency of your clinical definitions and generate high-fidelity synthetic patient data for testing.

---

## 🛠 1. Installation & Environment
Ensure you have your virtual environment activated and dependencies installed. Pancake relies on `z3-solver` for the logic engine and `rich` for the terminal interface.

### Setup Commands:
1. Create the environment:
   python -m venv .venv

2. Activate environment:
   # On Linux/Mac:
   source .venv/bin/activate
   # On Windows:
   .venv\Scripts\activate

3. Install dependencies:
   pip install -r requirements.txt

---

## 🏗 2. The Core Workflow
Pancake follows a strict **"Load → Audit → Generate"** sequence to ensure state consistency.

### Step A: Load the Base Criteria (CDEC)
The **Clinical Data Extraction Criteria** file defines variables (DOB, registration dates, etc.) and related constraints (e.g., a child must be at least 1 year old for Dose 1).
Command: python pancake.py cdec-load mmrv_cdec.toml

### Step B: Load the Measure Logic
The **Measure** file defines the specific clinical milestones or "Outcome" conditions you are tracking for a specific cohort (e.g., MMRV004).
Command: python pancake.py measure-load mmrv004.toml

### Step C: Audit the Logic (The Truth Table)
This command triggers the SMT solver to check every possible permutation of your logic for mathematical consistency.
Command: python pancake.py logic MMRV004

* **GREEN/RED T/F**: Indicates the state of each condition in that scenario.
* **INVALID!**: If a row is marked invalid, Z3 has proven that specific combination is **mathematically impossible** given your global constraints. This usually identifies a "dead end" in your clinical logic.

### Step D: Generate Synthetic Patients
Pancake can generate valid patient data. It finds every valid path in your truth table and generates realistic dates that satisfy all constraints. This can be used for testing purpose.
Command: python pancake.py generate-population MMRV004

*Outputs a CSV file: population_MMRV004.csv*

---

## 🔍 3. Inspection & Maintenance Commands

| Command | Purpose |
| :--- | :--- |
| python pancake.py cdec-show | View all loaded variables, descriptions, and global constraints. |
| python pancake.py measures-show | List all loaded measures and their condition counts. |
| python pancake.py info | Display the internal logic spec (EO macro, Null handling, etc.). |
| python pancake.py reset | **Wipes the session.** Use this if you update variable names or logic in your TOMLs. |

Note - the current state is saved in ./.pancake 
---

## 🧪 4. Logic Syntax Cheat Sheet

* **Date Math**: Dates are converted to integers (days since 1900-01-01). Use `PAT_DOB + 365` for "1 year after birth."
* **Null Handling**: `Null` is internally represented as `-1`. 
* **The EO() Macro**: `EO(DateA, DateB, ...)` returns the **Earliest Of** the provided dates, but is programmed to ignore `-1` (Null) values.
* **Ternary Logic**: `If(Condition, Result_If_True, Result_If_False)` can be used to handle conditional date assignments.
* **Logic Operators**: Use `And(a, b)`, `Or(a, b)`, and `Not(a)` for creating complex conditions.

---

## 📂 5. File Definitions
* **mmrv_cdec.toml**: The **Dictionary**. It defines what data points exist and how dates relate to each other globally.
* **mmrv004.toml**: The **Exam**. It defines the specific clinical questions that categorize a patient into a cohort bucket.
