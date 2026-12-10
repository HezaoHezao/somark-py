from __future__ import annotations
import json
import typer
from typing import Optional
from somark._exceptions import SoMarkError
from somark.cli._locale import tr
from somark.cli._output import print_error, print_usage_table
from somark.cli._session import SessionStoreError
import somark.cli._runtime as runtime


def account_scope_note() -> str:
    # 授权是按项目给的，余额却是整个账户的：不写明容易被当成这个项目的余额
    return tr(
        "以上是整个账户的余额，不区分项目",
        "These balances cover the whole account, not a single project.",
    )


def usage(
    format: str = typer.Option("table", "--format", help="Output format: text|json|table"),
):
    # 凭证照常由 make_client 选：--api-key > 只有一种就用那种 > 两种都有用配置更晚的
    client = runtime.make_client()
    try:
        u = client.usage.get()
        if format == "json":
            typer.echo(json.dumps(u.model_dump(), indent=2))
        elif format == "text":
            typer.echo(f"Paid Pages Remaining:  {u.remaining_paid_pages:,}")
            typer.echo(f"Free Pages Today:      {u.remaining_free_pages_today:,}")
            typer.echo(f"Free Pages This Month: {u.remaining_free_pages_this_month:,}")
            typer.echo(f"Dashboard: {u.dashboard_url}")
            typer.echo(account_scope_note())
        else:
            print_usage_table(
                u.remaining_paid_pages,
                u.remaining_free_pages_today,
                u.remaining_free_pages_this_month,
                u.dashboard_url,
                caption=account_scope_note(),
            )
    except SoMarkError as e:
        print_error(str(e))
        raise typer.Exit(2)
    except SessionStoreError as e:
        # 授权会话的令牌在请求时才从系统凭据库读出，续期后再写回；这时凭据库出错不能打出堆栈
        print_error(runtime.credential_store_message(e))
        raise typer.Exit(1)
