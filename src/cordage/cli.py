"""Build the argument parser for a cordage run.

The parser accepts a positional config file, the cordage-specific
options (``--trial-index``, ``--cordage-comment``, ``--output_dir``),
and one option per field of the (possibly nested) experiment
configuration dataclass.
"""

import dataclasses
from argparse import ArgumentParser
from collections.abc import Mapping
from enum import Enum
from itertools import chain
from pathlib import Path
from types import UnionType
from typing import TYPE_CHECKING, Any, Literal, NoReturn, Union, get_args, get_origin

from docstring_parser import parse as parse_docstring

from cordage.exceptions import InvalidValueError
from cordage.settings import Settings
from cordage.trial_index import match_trial_range
from cordage.utils.log import logger
from cordage.utils.type_resolution import resolve_type_annotations

if TYPE_CHECKING:
    from _typeshed import DataclassInstance


class MissingType:
    def __repr__(self) -> str:
        return "<MISSING>"


MISSING = MissingType()

SUPPORTED_PRIMITIVES = (int, bool, str, float, Path)


def is_bool_literal(arg_type: Any) -> bool:
    """Whether `arg_type` is a Literal with both boolean values.

    `in` compares by equality, so `Literal[0, 1]` contains both.
    `isinstance` is what separates real booleans from integers.
    """
    if get_origin(arg_type) is not Literal:
        return False

    choices = get_args(arg_type)
    return True in choices and False in choices and all(isinstance(c, bool) for c in choices)


class CordageArgumentParser(ArgumentParser):
    """Parser that raises Cordage errors for invalid values."""

    def error(self, message: str) -> NoReturn:
        raise InvalidValueError(message)


class RunParser:
    """Construct the argument parser for a cordage run.

    Adds the positional ``config_file`` argument, the
    cordage-specific options (``--trial-index``, ``--cordage-comment``
    and ``--output_dir``, unless disabled in the settings), and one
    option per (nested) field of the configuration dataclass.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        description: str | None,
        usage_str: str,
    ) -> None:
        self.settings = settings
        self.description = description
        self.usage_str = usage_str

    def build(self, config_cls: type["DataclassInstance"]) -> ArgumentParser:
        """Build the parser for the given dataclass."""
        parser = CordageArgumentParser(
            description=self.description,
            usage=self.usage_str,
            allow_abbrev=False,
        )

        parser.add_argument(
            ".",
            metavar="config_file",
            nargs="*",
            help="Top-level config files to load (optional); later files override earlier ones.",
            type=Path,
            default=MISSING,
        )

        if not self.settings.config_only:
            parser.add_argument(
                "--trial-index",
                type=match_trial_range,
                help="Execute only the specified trials (e.g. '1, 3-5, -2, 8-').",
                default=MISSING,
                dest=self.settings._trial_indices_key,
                metavar="[N|N-M,...]",
            )

            parser.add_argument(
                "--cordage-comment",
                type=str,
                help="Add a comment to the annotation of this series.",
                default=MISSING,
                dest=self.settings._experiment_comment_key,
                metavar="COMMENT",
            )

            parser.add_argument(
                "--output_dir",
                type=Path,
                help="Path to use as the output directory.",
                default=MISSING,
                dest=self.settings.param_name_output_dir,
                metavar="PATH",
            )

        self.arg_group_config = parser.add_argument_group("configuration")
        self.add_arguments_to_parser(config_cls)
        return parser

    def _add_argument_to_parser(
        self,
        arg_name: str,
        arg_type: Any,
        *,
        help: str,  # noqa: A002
        visited: frozenset,
        **kw,
    ) -> None:
        if arg_type is bool or is_bool_literal(arg_type):
            # Create a true/false flag -> the destination is identical
            self.arg_group_config.add_argument(
                f"--{arg_name}",
                action="store_true",
                default=MISSING,
                help=help + " (set the value to True)",
                **kw,
            )

            self.arg_group_config.add_argument(
                f"--not-{arg_name}",
                dest=arg_name,
                action="store_false",
                default=MISSING,
                help=help + " (set the value to False)",
                **kw,
            )
            return

        if get_origin(arg_type) is tuple:
            arg_type = get_origin(arg_type)

        # If the field is also a dataclass, recurse (nested config)
        if dataclasses.is_dataclass(arg_type):
            if not isinstance(arg_type, type):
                msg = f"Cannot build CLI options for non-class dataclass annotation: {arg_type!r}"
                raise TypeError(msg)
            self.arg_group_config.add_argument(
                f"--{arg_name}", type=Path, default=MISSING, help=help, metavar="PATH", **kw
            )
            return self.add_arguments_to_parser(arg_type, prefix=arg_name, visited=visited)

        # Look the fields annotation to determine which type of argument
        # to add

        # Choice field
        elif get_origin(arg_type) is Literal:
            # Value must be from this set
            choices = get_args(arg_type)

            literal_arg_type = type(choices[0])

            if any(not isinstance(c, literal_arg_type) for c in choices):
                logger.info(
                    "If Literal is used, all values must be of the same type (%s). Field will be "
                    "excluded from CLI options.",
                    arg_name,
                )
                return

            self.arg_group_config.add_argument(
                f"--{arg_name}",
                type=literal_arg_type,
                choices=choices,
                default=MISSING,
                help=help,
                **kw,
            )
            return

        elif get_origin(arg_type) in (Union, UnionType):
            args = [arg for arg in get_args(arg_type) if arg is not type(None)]

            if len(args) == 1:
                # optional
                return self._add_argument_to_parser(
                    arg_name, args[0], help=help, visited=visited, **kw
                )

            elif all(get_origin(a) is Literal for a in args):
                new_arg_type = Literal[tuple(chain(*(get_args(lit) for lit in args)))]  # ty: ignore[invalid-type-form]

                return self._add_argument_to_parser(
                    arg_name, new_arg_type, help=help, visited=visited, **kw
                )

            else:
                logger.info(
                    "`%s` has Union annotation with more than one type (other than none). Field "
                    "will be excluded from CLI options.",
                    arg_name,
                )

                return

        elif arg_type in SUPPORTED_PRIMITIVES:
            self.arg_group_config.add_argument(
                f"--{arg_name}", type=arg_type, default=MISSING, help=help, **kw
            )
            return

        elif isinstance(arg_type, type) and issubclass(arg_type, Enum):

            def enum_from_string(s: str) -> Enum:
                try:
                    return arg_type[s]
                except KeyError as e:
                    msg = f"Enum {arg_type} has no value {s}"
                    raise ValueError(msg) from e

            self.arg_group_config.add_argument(
                f"--{arg_name}",
                type=enum_from_string,
                default=MISSING,
                help=help,
                choices=list(arg_type),
            )
            return

        else:
            logger.info(
                "Field `%s` has unsupported type: %s. Field will be excluded from CLI options.",
                arg_name,
                str(arg_type),
            )

            return

    def add_arguments_to_parser(
        self,
        config_cls: type["DataclassInstance"],
        *,
        prefix: str | None = None,
        visited: frozenset = frozenset(),
    ) -> None:
        """Add all fields in the (nested) config class to the parser.

        Recursively iterate over the fields adding arguments to the
        parser.
        """

        if config_cls in visited:
            logger.warning(
                "Recursive config `%s` at `%s`; not expanded", config_cls.__name__, prefix
            )
            return

        visited = visited | {config_cls}

        # read documentation of config dataclass. If no help metadata is
        # given, this will be used a the help text.
        param_doc = {}
        if config_cls.__doc__ is not None:
            # parse doc text, to generate help text for fields
            for param in parse_docstring(config_cls.__doc__).params:
                param_doc[param.arg_name] = param.description

        # Iterate over all fields in the dataclass to add arguments to
        # the parser
        type_hints = resolve_type_annotations(config_cls)

        for field in dataclasses.fields(config_cls):
            if not field.init:
                continue

            if (
                prefix is None
                and field.name == self.settings.param_name_output_dir
                and not self.settings.config_only
            ):
                continue

            # Set prefixed argument name
            if prefix is not None:
                arg_name = f"{prefix}.{field.name}"
            else:
                arg_name = field.name

            # Retrieve help text
            help_text = field.metadata.get("help", param_doc.get(field.name, ""))

            if field.name not in type_hints:
                logger.warning(
                    "field %s: cannot resolve annotation %r; excluded from CLI options",
                    field.name,
                    field.type,
                )
                continue

            self._add_argument_to_parser(
                arg_name,
                type_hints[field.name],
                help=help_text,
                visited=visited,
            )


def remove_missing_values(data: Mapping) -> dict[str, Any]:
    return {k: v for k, v in data.items() if v is not MISSING}
