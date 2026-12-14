"""Shared code for the get-secret and set-secret tools."""

from __future__ import annotations

import argparse

from .secretspec import AUDIT_DIRNAME as AUDIT_DIRNAME
from .secretspec import AUDIT_FILENAME as AUDIT_FILENAME
from .secretspec import DESKTOP_ATTRIBUTE as DESKTOP_ATTRIBUTE
from .secretspec import INSTALL_HINTS as INSTALL_HINTS
from .secretspec import SecretError as SecretError
from .secretspec import SecretSpec as SecretSpec
from .secretspec import age_recipient_configured as age_recipient_configured
from .secretspec import append_audit as append_audit
from .secretspec import audit_invocation as audit_invocation
from .secretspec import audit_log_path as audit_log_path
from .secretspec import config_dir as config_dir
from .secretspec import config_path as config_path
from .secretspec import default_age_key_path as default_age_key_path
from .secretspec import example_config_entry as example_config_entry
from .secretspec import format_audit_line as format_audit_line
from .secretspec import format_command as format_command
from .secretspec import format_name_list as format_name_list
from .secretspec import load_config as load_config
from .secretspec import parse_policy as parse_policy
from .secretspec import require_tool as require_tool
from .secretspec import resolve_name as resolve_name
from .secretspec import secrets_file_path as secrets_file_path
from .secretspec import sops_config_path as sops_config_path
from .secretspec import sops_env as sops_env
from .secretspec import validate_config as validate_config
from .simpleyaml import YamlError as YamlError
from .simpleyaml import parse_simple_yaml as parse_simple_yaml
from .simpleyaml import yaml_get as yaml_get


def add_verbosity(parser: argparse.ArgumentParser) -> None:
    """Add the standard ``-v/--verbose`` flag (default off) to *parser*."""
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print progress output, not just errors.",
    )
