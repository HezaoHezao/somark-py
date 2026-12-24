from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Optional

import typer

from somark._exceptions import InvalidParamError, SoMarkError
from somark._models import Usage
from somark.cli._help import HELP_CONTEXT_SETTINGS, examples
from somark.cli._locale import tr
from somark.cli._output import console, print_error, print_usage_table
from somark.cli._session import SessionStoreError
import somark.cli._runtime as runtime

app = typer.Typer(
    help="Query remaining account pages and per-project usage.",
    no_args_is_help=False,
    context_settings=HELP_CONTEXT_SETTINGS,
)
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def account_scope_note() -> str:
    # 授权是按项目给的，余额却是整个账户的：不写明容易被当成这个项目的余额
    return tr(
        "以上是整个账户的余额，不区分项目",
        "These balances cover the whole account, not a single project.",
    )


def _parse_date(value: str) -> datetime:
    if not _DATE.fullmatch(value):
        raise InvalidParamError(tr(
            f"日期无效：{value}。请按 YYYY-MM-DD 格式输入有效日期",
            f"Dates must be YYYY-MM-DD: {value}",
        ))
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise InvalidParamError(tr(
            f"日期无效：{value}。请按 YYYY-MM-DD 格式输入有效日期",
            f"Not a real date: {value}",
        )) from exc


def _check_range(start_date: Optional[str], end_date: Optional[str]) -> None:
    start = _parse_date(start_date) if start_date else None
    end = _parse_date(end_date) if end_date else None
    if start and end and start > end:
        raise InvalidParamError(tr(
            "开始日期不能晚于结束日期",
            "The start date cannot be after the end date.",
        ))


def _usage_note() -> str:
    return tr(
        "用量只统计解析成功的任务，日期按提交时间。日期和项目筛选不影响上面的剩余页数。",
        "Usage counts successful parses by submission time. Dates and project filters do not change the remaining pages above.",
    )


def _blank(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    return text or None


def _print_projects(usage: Usage, output_format: str) -> None:
    block = usage.usage
    if not isinstance(block, dict):
        return
    window = block.get("range") if isinstance(block.get("range"), dict) else {}
    start = window.get("start_date") or tr("全部历史", "all history")
    end = window.get("end_date") or tr("今天", "today")
    projects = block.get("projects") if isinstance(block.get("projects"), list) else []
    if output_format == "text":
        typer.echo(f"Usage: {start} .. {end}")
        typer.echo(f"Used Pages: {int(block.get('total_pages') or 0):,}")
        for item in projects:
            if not isinstance(item, dict):
                continue
            project_id = item.get("project_id")
            name = item.get("project_name") or ""
            if project_id is None:
                label = name or tr("已删除或未归属", "Deleted or unassigned")
                typer.echo(f"—  {label}  {int(item.get('total_pages') or 0):,}")
            else:
                typer.echo(f"{project_id}  {name}  {int(item.get('total_pages') or 0):,}")
        typer.echo(_usage_note())
        return
    from rich.table import Table

    table = Table(title=f"Usage  {start} .. {end}", caption=_usage_note(), show_header=True, header_style="bold cyan")
    table.add_column("Project", style="dim")
    table.add_column("Name")
    table.add_column("Pages", justify="right")
    for item in projects:
        if not isinstance(item, dict):
            continue
        project_id = item.get("project_id")
        name = str(item.get("project_name") or "")
        pages = f"{int(item.get('total_pages') or 0):,}"
        if project_id is None:
            table.add_row("—", name or tr("已删除或未归属", "Deleted or unassigned"), pages)
        else:
            table.add_row(str(project_id), name, pages)
    console.print(f"Used Pages: {int(block.get('total_pages') or 0):,}")
    console.print(table)


def _limit(value) -> Optional[int]:
    return value if isinstance(value, int) else None


def _print_limits(usage: Usage, output_format: str) -> None:
    if output_format != "text":
        return
    daily = _limit(usage.daily_free_limit)
    monthly = _limit(usage.monthly_free_limit)
    if daily is not None:
        typer.echo(f"Daily Free Limit:      {daily:,}")
    if monthly is not None:
        typer.echo(f"Monthly Free Limit:    {monthly:,}")


def _with_code(exc: SoMarkError) -> str:
    """带上服务端的业务错误码，调用方靠它区分失败原因。本地校验的错误没有码。"""
    return f"{exc} (code {exc.code})" if exc.code > 0 else str(exc)


def _fail(exc: Exception) -> None:
    if isinstance(exc, InvalidParamError):
        print_error(_with_code(exc))
        raise typer.Exit(3)
    if isinstance(exc, SessionStoreError):
        print_error(runtime.credential_store_message(exc))
        raise typer.Exit(1)
    if isinstance(exc, SoMarkError):
        print_error(_with_code(exc))
        raise typer.Exit(2)
    raise exc


@app.callback(
    invoke_without_command=True,
    epilog=examples(
        "somark usage",
        "somark usage --project-id prj_60 --start-date 2026-11-11 --end-date 2026-12-10",
        "somark usage --format json",
    ),
)
def usage(
    format: str = typer.Option("table", "--format", help="Output format: text|json|table"),
    project_id: Optional[str] = typer.Option(
        None,
        "--project-id",
        help="Limit usage to this project. Omit to list every project. Remaining pages stay account-wide.",
    ),
    start_date: Optional[str] = typer.Option(
        None,
        "--start-date",
        help="Usage start date, YYYY-MM-DD. Omit to count all history. Does not change remaining pages.",
    ),
    end_date: Optional[str] = typer.Option(
        None,
        "--end-date",
        help="Usage end date, YYYY-MM-DD. Omit to count through today. Does not change remaining pages.",
    ),
):
    """查询各项目用量和账户剩余页数。不传项目时列出全部项目。也可用来确认凭证是否有效。"""
    client = runtime.make_client()
    try:
        start = _blank(start_date)
        end = _blank(end_date)
        _check_range(start, end)
        result = client.usage.get(
            project_id=_blank(project_id),
            start_date=start,
            end_date=end,
        )
        if format == "json":
            typer.echo(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
            return
        if format == "text":
            typer.echo(f"Paid Pages Remaining:  {result.remaining_paid_pages:,}")
            typer.echo(f"Free Pages Today:      {result.remaining_free_pages_today:,}")
            typer.echo(f"Free Pages This Month: {result.remaining_free_pages_this_month:,}")
            _print_limits(result, format)
            typer.echo(f"Dashboard: {result.dashboard_url}")
            typer.echo(account_scope_note())
        else:
            print_usage_table(
                result.remaining_paid_pages,
                result.remaining_free_pages_today,
                result.remaining_free_pages_this_month,
                result.dashboard_url,
                caption=account_scope_note(),
            )
            daily_limit = _limit(result.daily_free_limit)
            monthly_limit = _limit(result.monthly_free_limit)
            if daily_limit is not None or monthly_limit is not None:
                daily = "—" if daily_limit is None else f"{daily_limit:,}"
                monthly = "—" if monthly_limit is None else f"{monthly_limit:,}"
                console.print(f"Daily Free Limit: {daily}    Monthly Free Limit: {monthly}")
        if format != "json":
            _print_projects(result, format)
    except (SoMarkError, SessionStoreError) as exc:
        _fail(exc)
