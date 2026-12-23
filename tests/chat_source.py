"""BMO's chat code as one text, for the tests that check its wording: systems/chat.py, then each part of it in
systems/chat_parts (once the file is split), in name order."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def chat_source() -> str:
    parts = sorted((ROOT / "systems" / "chat_parts").glob("*.py"))
    return "\n".join(path.read_text(encoding="utf-8") for path in [ROOT / "systems" / "chat.py", *parts])


def chat_class(source=None):
    """BMO's Chat class as one ast.ClassDef, for the tests that take its methods by name: its own body, then the body of
    each part it's split into (the classes named ...Part), read from chat_source() as one text, so a node's lines are
    where it sits in that text."""
    import ast
    tree = ast.parse(chat_source() if source is None else source)
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    chat = next(node for node in classes if node.name == "Chat")
    parts = [node for node in classes if node.name.endswith("Part")]
    return ast.ClassDef(name="Chat", bases=chat.bases, keywords=chat.keywords, decorator_list=chat.decorator_list,
                        body=list(chat.body) + [item for part in parts for item in part.body],
                        lineno=chat.lineno, col_offset=chat.col_offset, end_lineno=chat.end_lineno,
                        end_col_offset=chat.end_col_offset, type_params=[])


@__import__("functools").lru_cache(maxsize=4)
def _chat_methods(text):
    import ast
    return {node.name: node for node in chat_class(text).body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def method_source(name, source=None):
    """The text of Chat's method `name`, from its def to its last line, wherever it is now: chat.py or one of its parts.
    For tests that used to cut chat.py's text from one def to the next, which stops working once the two are apart."""
    import ast
    text = chat_source() if source is None else source
    return ast.get_source_segment(text, _chat_methods(text)[name])


def methods_text(*names, source=None):
    """The text of several of Chat's methods, one after another in the order given."""
    return "\n\n".join(method_source(name, source) for name in names)
