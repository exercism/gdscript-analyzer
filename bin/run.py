#!/usr/bin/env python3
"""Generate a representation of a GDScript solution."""

import argparse
import dataclasses
import itertools
import json
import pathlib
import yaml

import gdtoolkit.parser
import gdtoolkit.linter
from lark import Token, Tree


def gdlintrc() -> dict:
    """Load the gdlint config."""
    path = pathlib.Path("gdlintrc")
    if path.exists():
        return yaml.load(pathlib.Path("gdlintrc").read_text(), Loader=yaml.Loader)
    return gdtoolkit.linter.DEFAULT_CONFIG


def load_config(input_path: pathlib.Path) -> dict | None:
    """Return the contents of .meta/config.json if it exists, or None."""
    config_path = input_path / ".meta/config.json"
    if not config_path.exists():
        return None
    return json.loads((input_path / ".meta/config.json").read_text())


def solution_files(slug: str, input_path: pathlib.Path) -> list[pathlib.Path]:
    """Return the solution files, based on the config.json if available, or the slug."""
    config = load_config(input_path)
    if config:
        files = config.get("files", {}).get("solution", [])
        if files:
            return [input_path / file for file in files]
    return input_path.glob("*.gd")


def load_ast(slug: str, input_path: pathlib.Path) -> list[tuple[pathlib.Path, Tree]]:
    """Return the AST Trees for each solution file."""
    return [
        (file, gdtoolkit.parser.parser.parse(file.read_text()))
        for file in solution_files(slug, input_path)
    ]


def simplifiable_if_else_statement(path: pathlib.Path, ast: Tree) -> list[dict[str, str]]:
    """Check for simpliable if-else statements.

    Based on https://pylint.readthedocs.io/en/stable/user_guide/messages/refactor/simplifiable-if-statement.html

    # gdscript
    if CONDITION:
        return true
    else:
        return false

    # AST
    if_stmt
      if_branch
        expr
          CONDITION
        return_stmt
          expr    true
      else_branch
        return_stmt
          expr    false
    """
    lines = []

    def is_return(t: Tree, expr: str) -> bool:
        return t == Tree("return_stmt", [Tree("expr", [Token("NAME", expr)])])

    def collect_simplifiable_if_else(t: Tree):
        for val_a, val_b in [("true", "false"), ("false", "true")]:
            if (
                t.data == "if_stmt"
                and len(t.children) == 2
                and len(t.children[0].children) == 2
                and len(t.children[1].children) == 1
                and is_return(t.children[0].children[1], val_a)
                and is_return(t.children[1].children[0], val_b)
            ):
                lines.append(t.meta.line)
        for i in t.children:
            if isinstance(i, Tree):
                collect_simplifiable_if_else(i)

    collect_simplifiable_if_else(ast)
    return [
        {"comment": "gdscript.simplifiable_if.if_else", "type": "actionable", "params": {"file": path.name, "line": line}}
        for line in lines
    ]


def simplifiable_if_return_statement(path: pathlib.Path, ast: Tree) -> list[dict[str, str]]:
    """Check for simpliable if-return statements.

    Based on https://pylint.readthedocs.io/en/stable/user_guide/messages/refactor/simplifiable-if-statement.html

    # gdscript
    if CONDITION:
        return true
    return false

    # AST
    if_stmt
      if_branch
        expr
          CONDITION
        return_stmt
          expr    true
    return_stmt
      expr    false
    """
    lines = []

    def is_return(t: Tree, expr: str) -> bool:
        return t == Tree("return_stmt", [Tree("expr", [Token("NAME", expr)])])

    def collect_simplifiable_if_return(t: Tree):
        for a, b in itertools.pairwise(t.children):
            if not (isinstance(a, Tree) and isinstance(b, Tree)):
                continue
            for val_a, val_b in [("true", "false"), ("false", "true")]:
                if (
                    a.data == "if_stmt"
                    and len(a.children) == 1
                    and len(a.children[0].children) == 2
                    and is_return(a.children[0].children[1], val_a)
                    and is_return(b, val_b)
                ):
                    lines.append(a.meta.line)

        for i in t.children:
            if isinstance(i, Tree):
                collect_simplifiable_if_return(i)

    collect_simplifiable_if_return(ast)
    return [
        {"comment": "gdscript.simplifiable_if.if_return", "type": "actionable", "params": {"file": path.name, "line": line}}
        for line in lines
    ]


def linter_comments(path: pathlib.Path, problems: list[gdtoolkit.linter.problem.Problem]) -> list[dict[str, str]]:
    """Convert linter problems to Exercism comments.

    Combine repeated offenses of certain types into a single comment.
    """
    combine = ["trailing-whitespace", "mixed-tabs-and-spaces"]
    comments = []
    combined = {}
    for problem in problems:
        # Assemble the comment
        params = dataclasses.asdict(problem)
        params["file"] = path.name
        comment = {"comment": "gdscript.gdlint.finding", "type": "actionable", "params": params}
        name = params["name"]
        # Certain comments can be grouped so they are not repeated.
        if name in combine:
            if name not in combined:
                combined[name] = {"comment": comment, "lines": []}
            combined[name]["lines"].append(params["line"])
        else:
            comments.append(comment)

    # Combined comments are turned into a single comment referencing multiple lines.
    for data in combined.values():
        comment = data["comment"]
        lines = sorted(data["lines"])[:5]
        comment["params"]["line"] = ", ".join(str(i) for i in lines)
        comments.append(comment)

    return comments


def write_output(output_path: pathlib.Path, comments: list[dict], tags: list[str]) -> None:
    """Write the representer files."""
    if not output_path.exists():
        output_path.mkdir(parents=True, exist_ok=True)

    (output_path / "tags.json").write_text(json.dumps({"tags": tags}, indent=2) + "\n")
    (output_path / "analysis.json").write_text(json.dumps({"comments": comments}, indent=2, sort_keys=True) + "\n")


def arg_parser() -> argparse.ArgumentParser:
    """Return an ArgumentParser."""
    parser = argparse.ArgumentParser()
    parser.add_argument("slug")
    parser.add_argument("input_dir")
    parser.add_argument("output_dir")
    return parser


def main() -> None:
    """Generate a representation."""
    args = arg_parser().parse_args()
    slug = args.slug
    input_path = pathlib.Path(args.input_dir)
    output_path = pathlib.Path(args.output_dir)

    print(f"== Analyzing {args.slug!r} ==")
    comments = []
    config = gdlintrc()
    for solution_file in solution_files(slug, input_path):
        ast = gdtoolkit.parser.parser.parse(solution_file.read_text(), gather_metadata=True)
        comments.extend(linter_comments(solution_file, gdtoolkit.linter.lint_code(solution_file.read_text())))
        comments.extend(simplifiable_if_else_statement(solution_file, ast))
        comments.extend(simplifiable_if_return_statement(solution_file, ast))

    levels = {"essential": 0, "actionable": 1, "informative": 2, "celebratory": 3}
    comments.sort(key=lambda x: (levels[x.get("type", "informative")], x["params"]["file"], x["params"].get("line", 0)))

    tags = []

    write_output(output_path, comments, tags)
    print(f"== Done {args.slug!r} ==")


if __name__ == "__main__":
    main()
