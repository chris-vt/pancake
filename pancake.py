import click
import pickle
import os
import re
import itertools
import csv
import random
from pathlib import Path
from z3 import *
from dataclasses import dataclass
from datetime import datetime, timedelta
from rich.console import Console
from rich.table import Table

# --- Logic Engine ---

@dataclass
class Condition:
    short: str
    long: str
    logic_str: str
    expr: Any

class ClinicalDataExtractionCriteria:
    def __init__(self):
        self.name = "Unknown"
        self.anchor_date = datetime(1900, 1, 1)
        self.vars = {}
        self.metadata = {}
        self.base_constraints = []
        self.raw_constraints = []
        
        # System Defaults
        self.addClinicalCriteria("Null", "System Default for missing values")
        self.addConstraint("Null == -1")

    def __getstate__(self):
        """Strategic serialization: Clear Z3 pointers before pickling."""
        state = self.__dict__.copy()
        state['vars'] = {}  
        state['base_constraints'] = []  
        return state

    def __setstate__(self, state):
        """Deserialization: Re-build Z3 context from strings."""
        self.__dict__.update(state)
        for name in list(self.metadata.keys()):
            self.vars[name] = Int(name)
        
        temp_constraints = self.raw_constraints[:]
        self.raw_constraints = []
        self.base_constraints = []
        for c in temp_constraints:
            self.addConstraint(c)

    def date_to_int(self, date_str):
        target_date = datetime.strptime(date_str, "%Y-%m-%d")
        return (target_date - self.anchor_date).days

    def addClinicalCriteria(self, name, desc):
        if name in self.vars: return self.vars[name]
        z3_var = Int(name)
        self.vars[name] = z3_var
        self.metadata[name] = desc
        return z3_var

    def addConstraint(self, logic_str):
        if logic_str not in self.raw_constraints:
            self.raw_constraints.append(logic_str)
        
        expanded = self._expand_eo_macro(logic_str)
        if isinstance(expanded, list):
            for part in expanded:
                processed = self._process_date_literals(part)
                self.base_constraints.append(self._compile(processed))
        else:
            processed = self._process_date_literals(expanded)
            self.base_constraints.append(self._compile(processed))

    def _expand_eo_macro(self, logic_str):
        match = re.search(r'(\w+)\s*==\s*EO\((.*?)\)', logic_str)
        if match:
            target = match.group(1)
            sources = [s.strip() for s in match.group(2).split(',')]
            lte = [f"{target} <= {s}" for s in sources]
            at_least_one = f"Or(" + ", ".join([f"{target} == {s}" for s in sources]) + ")"
            return lte + [at_least_one]
        return logic_str

    def _process_date_literals(self, logic_str):
        date_pattern = r'\b\d{4}-\d{2}-\d{2}\b'
        return re.sub(date_pattern, lambda m: str(self.date_to_int(m.group(0))), logic_str)

    def _compile(self, logic_str, strict_atomic=False):
        if strict_atomic:
            for word in ['And', 'Or', 'Not', 'If', 'Implies']:
                if re.search(rf'\b{word}\b', logic_str, re.IGNORECASE):
                    raise ValueError(f"Logic Error: '{logic_str}' cannot contain '{word}'.")
        
        context = {**self.vars, 'And': And, 'Or': Or, 'Not': Not, 'If': If}
        return eval(logic_str, {"__builtins__": {}}, context)

    def load_from_toml(self, file_path):
        import toml
        data = toml.load(file_path)
        self.name = data.get("name", "Unknown")
        for var in data.get('variables', []):
            self.addClinicalCriteria(var['name'], var.get('desc', ''))
        constraints = data.get('constraints', [])
        if isinstance(constraints, dict): constraints = constraints.get('constraints', [])
        for const in constraints:
            self.addConstraint(const)

class ClinicalCohortLogic:
    def __init__(self, measure_id, criteria: ClinicalDataExtractionCriteria):
        self.measure_id = measure_id
        self.criteria = criteria
        self.conditions = []
        self.path_registry = []

    def __getstate__(self):
        state = self.__dict__.copy()
        state['conditions'] = [(c.short, c.long, c.logic_str) for c in self.conditions]
        return state

    def __setstate__(self, state):
        raw_data = state['conditions']
        state['conditions'] = []
        self.__dict__.update(state)
        for short, long, logic in raw_data:
            self.add_condition(short, long, logic)

    def add_condition(self, short, long, logic):
        expr = self.criteria._compile(logic, strict_atomic=True)
        self.conditions.append(Condition(short, long, logic, expr))

    def print_truth_table(self, silent=False):
        self.path_registry = []
        short_names = [c.short for c in self.conditions]
        exprs = [c.expr for c in self.conditions]

        if not silent:
            console.print("\n")
            header_line = "=" * 60
            header_text = f"TRUTH TABLE: {self.measure_id}".center(60)
            console.print(f"[orange1]{header_line}[/]")
            console.print(f"[bold orange1]{header_text}[/]")
            console.print(f"[orange1]{header_line}[/]")

            console.print("[magenta]Legend:[/magenta]")
            for c in self.conditions: 
                console.print(f"  [cyan]{c.short:<15}[/][grey100]: {c.long}[/]")
            
            console.print("-" * 60)
            header = "ID | " + " | ".join(short_names) + " | Logic"
            console.print(f"[bright_white]{header}[/]")
            console.print("-" * len(header))

        for idx, combo in enumerate(itertools.product([True, False], repeat=len(exprs))):
            s = Solver()
            s.add(self.criteria.base_constraints)
            for expr, val in zip(exprs, combo):
                s.add(expr if val else Not(expr))
            
            is_valid = s.check() == sat
            self.path_registry.append((combo, is_valid))
            
            if not silent:
                status = "[red]INVALID![/red]" if not is_valid else ""
                formatted_combo = []
                for v in combo:
                    char = " T " if v else " F "
                    color = "green" if v else "red"
                    formatted_combo.append(f"[{color}]{char}[/]")
                
                row_content = " | ".join(formatted_combo)
                console.print(f"{idx:<2} | {row_content} | {status}")
        
        if not silent:
            console.print("-" * 60 + "\n")

    def create_sample_population(self, filename):
        var_names = [v for v in self.criteria.vars.keys() if v != "Null"]
        total = 0
        with open(filename, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['Patient_ID', 'Path_ID'] + var_names)
            for idx, (combo, is_valid) in enumerate(self.path_registry):
                if not is_valid: continue
                s = Solver(); s.add(self.criteria.base_constraints)
                for i, val in enumerate(combo): s.add(self.conditions[i].expr if val else Not(self.conditions[i].expr))
                for _ in range(random.randint(1, 10)):
                    if s.check() == sat:
                        m = s.model(); total += 1
                        writer.writerow([total, idx] + [self._format_date(m[self.criteria.vars[v]]) for v in var_names])
                        s.add(Or([v != m[v] for v in self.criteria.vars.values()]))
        console.print(f"\n[green]🥞 Pancake:[/green] Generated {total} patients in [cyan]{filename}[/cyan]")

    def _format_date(self, z3_val):
        if z3_val is None: return "N/A"
        val = z3_val.as_long()
        if val == -1: return "Null"
        return (self.criteria.anchor_date + timedelta(days=val)).strftime("%Y-%m-%d")

# --- CLI Implementation ---

# Establish home directory state storage
PANCAKE_DIR = Path(__file__).parent / ".pancake"
STATE_FILE = PANCAKE_DIR / "state.pkl"
console = Console()

def ensure_storage():
    if not PANCAKE_DIR.exists():
        PANCAKE_DIR.mkdir(parents=True, exist_ok=True)

def save_state(cdec=None, measures=None):
    ensure_storage()
    existing_cdec = None
    existing_measures = {}
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, 'rb') as f:
                state = pickle.load(f)
                existing_cdec = state.get('cdec')
                existing_measures = state.get('measures', {})
        except: pass
    new_state = {'cdec': cdec if cdec else existing_cdec, 'measures': existing_measures}
    if measures: new_state['measures'][measures.measure_id] = measures
    with open(STATE_FILE, 'wb') as f:
        pickle.dump(new_state, f)

def load_full_state():
    if not STATE_FILE.exists():
        console.print("[red]Error:[/red] No session found. Run `cdec-load` first.")
        raise click.Abort()
    with open(STATE_FILE, 'rb') as f:
        return pickle.load(f)

@click.group()
def cli():
    """Pancake: Clinical Cohort Logic Engine."""
    pass

@cli.command("reset")
def reset():
    """Clear the current session and stored state."""
    if STATE_FILE.exists():
        STATE_FILE.unlink()
        console.print("[yellow]Session cleared.[/yellow]")
    else: console.print("No session to clear.")

@cli.command("cdec-load")
@click.argument("toml_file", type=click.Path(exists=True))
def cdec_load(toml_file):
    """Load a CDEC TOML file."""
    try:
        cdec = ClinicalDataExtractionCriteria()
        cdec.load_from_toml(toml_file)
        save_state(cdec=cdec)
        console.print(f"[green]🥞 Pancake:[/green] Loaded [orange1]{cdec.name}[/orange1] criteria from [cyan]{toml_file}[/cyan]")
    except Exception as e: console.print(f"[red]Error:[/red] {e}")

@cli.command("cdec-show")
def cdec_show():
    """Display the currently loaded Clinical Data Extraction Criteria."""
    state = load_full_state()
    cdec = state['cdec']
    console.print("\n")
    header_line = "=" * 60
    header_text = f"CLINICAL DATA EXTRACTION CRITERIA: {cdec.name}".center(60)
    console.print(f"[orange1]{header_line}[/]")
    console.print(f"[bold orange1]{header_text}[/]")
    console.print(f"[orange1]{header_line}[/]")
    console.print("[magenta]Variables:[/magenta]")
    var_table = Table(header_style="bright_white", box=None, padding=(0, 2))
    var_table.add_column("Variable", style="cyan", width=25)
    var_table.add_column("Description", style="grey100")
    for name, desc in cdec.metadata.items():
        var_table.add_row(name, desc)
    console.print(var_table)
    console.print("\n")
    console.print("[magenta]Constraints:[/magenta]")
    for c in cdec.raw_constraints:
        console.print(f"  [grey100]- {c}[/grey100]")

@cli.command("measure-load")
@click.argument("toml_file", type=click.Path(exists=True))
def measure_load(toml_file):
    """Load a Measure Logic TOML (e.g. MMRV004)."""
    state = load_full_state()
    import toml
    try:
        data = toml.load(toml_file)
        m_id = data.get("name")
        measure = ClinicalCohortLogic(m_id, state['cdec'])
        for cond in data.get('conditions', []):
            measure.add_condition(cond['short'], cond['long'], cond['logic'])
        save_state(measures=measure)
        console.print(f"[green]🥞 Pancake:[/green] Loaded measure [orange1]{m_id}[/orange1]")
    except Exception as e: console.print(f"[red]Error:[/red] {e}")

@cli.command("measures-show")
def measures_show():
    """List all loaded measures."""
    state = load_full_state()
    measures = state.get('measures', {})
    table = Table(show_header=True, header_style="yellow", box=None, padding=(0, 4), show_edge=False)
    table.add_column("Measure Name"); table.add_column("Conditions Count", justify="center")
    for m_id, m_obj in measures.items(): table.add_row(m_id, str(len(m_obj.conditions)))
    console.print("-" * 40); console.print(table); console.print("-" * 40)

@cli.command("logic")
@click.argument("measure_name")
def logic(measure_name):
    """Generate Truth Table for a measure."""
    state = load_full_state()
    measure = state.get('measures', {}).get(measure_name)
    if not measure: return console.print(f"[red]Error:[/red] {measure_name} not found.")
    measure.print_truth_table()

@cli.command("generate-population")
@click.argument("measure_name")
def generate_population(measure_name):
    """Generate CSV population for a measure."""
    state = load_full_state()
    measure = state.get('measures', {}).get(measure_name)
    if not measure: return console.print(f"[red]Error:[/red] {measure_name} not found.")
    measure.print_truth_table(silent=True)
    measure.create_sample_population(f"population_{measure_name}.csv")

@cli.command("info")
def info():
    """Display the logic specification and TOML schema reference."""
    console.print("\n")
    header_line = "=" * 60
    header_text = "PANCAKE LOGIC SPECIFICATION".center(60)
    console.print(f"[orange1]{header_line}[/]")
    console.print(f"[bold orange1]{header_text}[/]")
    console.print(f"[orange1]{header_line}[/]")

    # 1. Macro Section
    console.print("[magenta]Functional Macros & Logic:[/magenta]")
    console.print("  [cyan]EO(v1, v2, ...)[/] : 'Earliest Of'. Returns the minimum value that is NOT Null.")
    console.print("                   Note: Automatically handles Null (-1) so it doesn't count as 'earliest'.")
    console.print("  [cyan]If(cond, T, F)[/]  : Ternary logic. Example: [grey100]If(Age > 5, Date, Null)[/]")
    console.print("  [cyan]And/Or/Not[/]      : Standard logical operators for CDEC constraints.")

    # 2. Values Section
    console.print("\n[magenta]Reserved Values & Dates:[/magenta]")
    console.print("  [cyan]Null[/]             : Internal value is -1. Use to represent missing dates.")
    console.print("  [cyan]YYYY-MM-DD[/]       : String dates are auto-converted to integers.")
    console.print("  [cyan]Date Math[/]        : Dates are integers. Use [grey100]Date + 365[/] for +1 year.")

    # 3. CDEC Schema
    console.print("\n[magenta]--- CDEC TOML TEMPLATE ---[/magenta]")
    console.print("  [grey100]name = 'COHORT_NAME'[/]")
    console.print("  [grey100][[ variables ]][/]")
    console.print("  [grey100]name = 'VAR_ID'[/]")
    console.print("  [grey100]desc = 'Description of field'[/]")
    console.print("  [grey100][ constraints ][/]")
    console.print("  [grey100]constraints = ['VAR_ID > 0', 'VAR2 == EO(V3, V4)'][/]")

    # 4. Measure Schema
    console.print("\n[magenta]--- MEASURE TOML TEMPLATE ---[/magenta]")
    console.print("  [grey100]name = 'MEASURE_NAME'[/]")
    console.print("  [grey100][[ conditions ]][/]")
    console.print("  [grey100]short = 'ShortLabel'           # Table Column Header[/]")
    console.print("  [grey100]long  = 'Clinical Description' # Legend Entry[/]")
    console.print("  [grey100]logic = 'PPED - PAT_DOB >= 365' # Simple Binary Result[/]")
    
    console.print("-" * 60 + "\n")

if __name__ == "__main__":
    cli()