"""Run the local policy desk or its reproducible static publication review."""
import argparse
import json
import sys
from pathlib import Path

from catalog.bundle import load_bundle
from catalog.fields import InputError
from policy.profiles import load_profiles
from release.packet import build_review_archive, verify_archive
from release.export import export_delivery, verify_delivery
from release.store import Shelf
from review.plan import PlanBook
from web.application import Desk
from web.server import ReviewServer

DEFAULT = Path(__file__).parent / "sample"


def emit(document, output=None):
    text = json.dumps(document, indent=2, ensure_ascii=False)
    if output:
        Path(output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


def book(args):
    return PlanBook(load_bundle(args.catalog), load_profiles(args.catalog))


def inspect(args):
    plans = book(args)
    if args.entry and args.profile:
        emit(plans.get(args.entry, args.profile).audit(), args.output)
        return
    emit({
        "build": plans.bundle.inventory(),
        "plans": [plan.summary() for plan in plans.all()],
        "profiles": [p.descriptor() for p in plans.profiles.values()],
    }, args.output)


def build(args):
    plans = book(args)
    data, summary = build_review_archive(plans)
    verified = verify_archive(data)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    emit({"output": str(target), **summary, **verified})


def verify(args):
    emit(verify_archive(Path(args.archive).read_bytes()))


def export(args):
    shelf = Shelf(args.database)
    try:
        data = export_delivery(shelf, args.packet)
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        emit(verify_delivery(data, args.packet))
    finally:
        shelf.close()


def verify_sealed(args):
    emit(verify_delivery(Path(args.archive).read_bytes(), args.packet))


def serve(args):
    desk = Desk(args.catalog, args.database)
    server = ReviewServer(desk, args.port)
    server.verbose = args.verbose
    print(server.origin, flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        desk.shelf.close()


def parser():
    root = argparse.ArgumentParser(description="PolicyPreview local publication desk")
    commands = root.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("inspect", help="check declarations without starting the browser")
    audit.add_argument("--catalog", type=Path, default=DEFAULT)
    audit.add_argument("--entry")
    audit.add_argument("--profile")
    audit.add_argument("--output")
    audit.set_defaults(run=inspect)
    publication = commands.add_parser("build", help="compile and verify static previews")
    publication.add_argument("--catalog", type=Path, default=DEFAULT)
    publication.add_argument("--output", default="build/review.zip")
    publication.set_defaults(run=build)
    checking = commands.add_parser("verify", help="read back the compiled archive")
    checking.add_argument("archive")
    checking.set_defaults(run=verify)
    sealed = commands.add_parser("export", help="export an existing sealed reader packet")
    sealed.add_argument("packet")
    sealed.add_argument("--database", default="state/shelf.sqlite")
    sealed.add_argument("--output", default="build/reader.zip")
    sealed.set_defaults(run=export)
    archived = commands.add_parser("verify-delivery", help="verify a sealed reader archive")
    archived.add_argument("archive")
    archived.add_argument("--packet")
    archived.set_defaults(run=verify_sealed)
    server = commands.add_parser("serve", help="start the local desk")
    server.add_argument("--catalog", type=Path, default=DEFAULT)
    server.add_argument("--database", default="state/shelf.sqlite")
    server.add_argument("--port", type=int, default=8123)
    server.add_argument("--verbose", action="store_true")
    server.set_defaults(run=serve)
    return root


def main():
    cli = parser()
    args = cli.parse_args()
    if args.command == "inspect" and bool(args.entry) != bool(args.profile):
        cli.error("choose both an entry and a policy")
    try:
        args.run(args)
    except (InputError, OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
