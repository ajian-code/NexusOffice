"""Server-rendered static page fragments, without a frontend build step."""

from jinja2 import Environment, FileSystemLoader, select_autoescape


class Pages:
    def __init__(self, root):
        self.environment = Environment(
            loader=FileSystemLoader(root / "templates"),
            autoescape=select_autoescape(["html"]),
            keep_trailing_newline=True,
        )

    def render(self, name, **context):
        return self.environment.get_template(name + ".html").render(**context)
