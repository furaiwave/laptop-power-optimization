#!/usr/bin/env python3
"""Syntax validation for all Python files in the project."""

import ast
import sys
from pathlib import Path

def validate_file(filepath: Path) -> tuple[bool, str]:
    try:
        with open(filepath, 'r', encoding='utf-8') as f:
            source = f.read()
        ast.parse(source, filename=str(filepath))
        return True, "OK"
    except SyntaxError as e:
        return False, f"SyntaxError: {e.msg} at line {e.lineno}"
    except Exception as e:
        return False, f"Error: {e}"

def main():
    root = Path(__file__).parent
    python_files = [p for p in root.rglob("*.py") if ".venv" not in p.parts]
    
    print(f"Validating {len(python_files)} Python files...\n")
    
    all_ok = True
    for filepath in sorted(python_files):
        ok, msg = validate_file(filepath)
        status = "✓" if ok else "✗"
        rel_path = filepath.relative_to(root)
        print(f"{status} {rel_path}: {msg}")
        if not ok:
            all_ok = False
    
    print()
    if all_ok:
        print("All files passed syntax validation!")
        return 0
    else:
        print("Some files have syntax errors!")
        return 1

if __name__ == "__main__":
    sys.exit(main())