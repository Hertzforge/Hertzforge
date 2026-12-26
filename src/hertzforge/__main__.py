"""The ``hertzforge`` command: ``hertzforge --version`` prints the version,
``hertzforge serve`` starts the analysis service, ``hertzforge check-solver``
says which sparse solver this installation factors with, ``hertzforge
convert-run FOLDER [-o OUTPUT]`` converts a run folder into a project file,
``hertzforge export-animation PROJECT -o PAGE --geometry NAME ...`` writes a geometry's
animation as one page that plays offline (`hertzforge.animation`), and ``hertzforge record
PROJECT -o VIDEO --geometry NAME ...`` records it to an MP4 with no window open
(`hertzforge.record`), and ``hertzforge still PROJECT -o PICTURE --geometry NAME --dofs ...``
draws it with DOFs as arrows to a PNG (`hertzforge.still`), with ``--stress`` its elements in the
colors of an RMS stress or of two compared, or with ``--data``, ``--shapes`` or
``--strain-stress`` one frame of its animation (`hertzforge.record.picture`), and ``hertzforge
figure PROJECT -o PICTURE --data NAME ...`` draws a plot of data to a PNG, as the app draws it
(`hertzforge.figure`)."""

import argparse
import json
from collections.abc import Callable

from hertzforge import __version__


def main(argv: list[str] | None = None) -> int:
    """Run the ``hertzforge`` command line on `argv` (``sys.argv[1:]`` when
    None) and return the exit status.

    ``serve`` hands everything after it to the service's own parser, so
    the service's options are not repeated here. With no command it opens
    the interface in a browser (`_open_app`).
    """
    parser = argparse.ArgumentParser(
        prog="hertzforge",
        description="Hertzforge: data acquisition and structural dynamics in one toolset. "
                    "With no command, it opens the interface in a browser.",
        epilog="https://github.com/hertzforge/hertzforge",
    )
    parser.add_argument("--version", action="version", version=f"hertzforge {__version__}")
    commands = parser.add_subparsers(dest="command")
    # the service parses its own options, so `hertzforge serve --help` is its help
    commands.add_parser("serve", add_help=False,
                        help="start the analysis service (sds/1 over WebSocket)")
    # the client parses its own options, so `hertzforge client --help` is its help
    commands.add_parser("client", add_help=False,
                        help="talk to the control or analysis service from the command line "
                             "(sds/1): state, call, watch, claim, release, run, ops, op")
    # the packaged builds are tested with it: a bundle that leaves oneMKL out
    # still solves, through SuperLU, many times slower on a large model
    commands.add_parser("check-solver",
                        help="check that the sparse modal solve uses the solver this "
                             "machine should: Accelerate on a Mac, PARDISO on x86-64 "
                             "Windows and Linux; exit 1 when it does not")
    # a run folder into a project file, as a process of its own, so a
    # large run converts without holding up anything else
    convert = commands.add_parser(
        "convert-run",
        help="convert a run folder into a .hforge project file "
             "(<run name>.hforge inside the folder unless -o names another)")
    convert.add_argument("folder", help="the run folder, or the run.json inside it")
    convert.add_argument("-o", "--output", help="the project file to write")
    export = commands.add_parser(
        "export-animation",
        help="write a geometry's animation, drawn by the app's own 3-D view with its "
             "controls, as one HTML page that plays offline (for an iframe in a presentation)")
    export.add_argument("project", help="the project file (.hforge)")
    export.add_argument("-o", "--output", required=True, help="the page to write (.html)")
    export.add_argument("--geometry", required=True, help="the geometry drawn")
    export.add_argument("--data", help="data played on it: measured motion, or modal "
                                       "coordinates through --shapes")
    export.add_argument("--shapes", help="the shape set: its modes alone, or the one --data's "
                                         "modal coordinates are of")
    export.add_argument("--mode", type=int, default=1,
                        help="the mode the page opens at, from 1, when there is no --data")
    export.add_argument("--scale", type=float, default=1.0,
                        help="the amplitude the page opens at, times the app's own (default 1)")
    export.add_argument("--opacity", type=float, default=1.0,
                        help="how solid the surface opens, above 0 to 1 (default 1, solid)")
    export.add_argument("--view", default="iso",
                        help="the view the page opens looking from: iso (the geometry's own), "
                             "front, back, left, right, top or bottom (default iso)")
    export.add_argument("--eye", help="X,Y,Z: the direction from the model to the camera the "
                                      "page opens with, in place of --view")
    export.add_argument("--up", help="X,Y,Z: which way is up with --eye (default 0,0,1)")
    export.add_argument("--frame", nargs="+", metavar="GROUP",
                        help="element groups of the geometry the page opens framed on, the "
                             "rest still drawn (default: the whole model)")
    export.add_argument("--theme", choices=("dark", "light"),
                        help="the app's dark or light look (default: the reader's own)")
    export.add_argument("--title", help="the page's title (default: the view's)")
    record = commands.add_parser(
        "record",
        help="record a geometry's animation, as the app's 3-D view plays it, to an MP4 "
             "with no window open (needs Chrome and ffmpeg)")
    record.add_argument("project", help="the project file (.hforge)")
    record.add_argument("-o", "--output", required=True, help="the video to write (.mp4)")
    record.add_argument("--geometry", required=True, help="the geometry drawn")
    record.add_argument("--data", help="data played on it: measured motion, or modal "
                                       "coordinates through --shapes")
    record.add_argument("--shapes", help="the shape set: its modes alone, or the one --data's "
                                         "modal coordinates are of")
    record.add_argument("--mode", type=int, default=1,
                        help="the mode played, from 1, when there is no --data (default 1)")
    record.add_argument("--size", default="1920x1080", help="WIDTHxHEIGHT in pixels "
                                                            "(default 1920x1080)")
    record.add_argument("--fps", type=float, default=30.0, help="frames per second (default 30)")
    record.add_argument("--speed", type=float,
                        help="the fraction of real time --data plays at (default 1: real time)")
    record.add_argument("--seconds", type=float,
                        help="the video's length in seconds, in place of --speed or --cycles")
    record.add_argument("--cycles", type=float, default=3.0,
                        help="cycles a mode swings (default 3)")
    record.add_argument("--scale", type=float, default=1.0,
                        help="times the app's own amplitude (default 1)")
    record.add_argument("--magnification", type=float,
                        help="in place of --scale, for measured displacement: the displacement "
                             "drawn over the true one")
    record.add_argument("--opacity", type=float, default=1.0,
                        help="how solid the surface is drawn, above 0 to 1 (default 1, solid)")
    record.add_argument("--view", default="iso",
                        help="iso (the geometry's own view), front, back, left, right, top or "
                             "bottom (default iso)")
    record.add_argument("--eye", help="X,Y,Z: the direction from the model to the camera, in "
                                      "place of --view")
    record.add_argument("--up", help="X,Y,Z: which way is up with --eye (default 0,0,1)")
    record.add_argument("--frame", nargs="+", metavar="GROUP",
                        help="element groups of the geometry to frame, the rest still drawn "
                             "(default: the whole model)")
    record.add_argument("--theme", default="dark", choices=("dark", "light"),
                        help="the app's dark or light look (default dark)")
    _coloring_arguments(record)
    still = commands.add_parser(
        "still",
        help="draw a geometry with the DOFs of data or channel tables as arrows, as the app's "
             "3-D view draws them, or with its elements colored by a stress, to a PNG with no "
             "window open (needs Chrome)")
    still.add_argument("project", help="the project file (.hforge)")
    still.add_argument("-o", "--output", required=True, help="the picture to write (.png)")
    still.add_argument("--geometry", required=True, help="the geometry drawn")
    still.add_argument("--dofs", nargs="+", default=(), metavar="OBJECT",
                       help="data or channel tables whose DOFs are drawn as arrows, a force "
                            "pointing in")
    still.add_argument("--on", help="the geometry the DOFs' node ids belong to (default: the "
                                    "one linked with each object); on another geometry than "
                                    "--geometry they are placed by position")
    still.add_argument("--distance", type=float,
                       help="how far a DOF's node may be from the nearest node of --geometry, "
                            "meters when the units are defined (default: the match distance "
                            "DOF Mapping opens on)")
    still.add_argument("--size", default="1920x1080", help="WIDTHxHEIGHT in pixels "
                                                           "(default 1920x1080)")
    still.add_argument("--opacity", type=float, default=1.0,
                       help="how solid the surface is drawn, above 0 to 1 (default 1, solid)")
    still.add_argument("--view", default="iso",
                       help="iso (the geometry's own view), front, back, left, right, top or "
                            "bottom (default iso)")
    still.add_argument("--eye", help="X,Y,Z: the direction from the model to the camera, in "
                                     "place of --view")
    still.add_argument("--up", help="X,Y,Z: which way is up with --eye (default 0,0,1)")
    still.add_argument("--frame", nargs="+", metavar="GROUP",
                       help="element groups of the geometry to frame, the rest still drawn "
                            "(default: the whole model)")
    still.add_argument("--theme", default="dark", choices=("dark", "light"),
                       help="the app's dark or light look (default dark)")
    labels = still.add_mutually_exclusive_group()
    labels.add_argument("--labels", dest="labels", action="store_true", default=None,
                        help="write each arrow's DOF at its free end (default: for 40 arrows or "
                             "fewer)")
    labels.add_argument("--no-labels", dest="labels", action="store_false",
                        help="write no DOF labels")
    still.add_argument("--stress", metavar="NAME",
                       help="an RMS stress of the project, or a comparison of two, whose elements "
                            "are colored with its legend, the rest gray; --color-max and --units "
                            "set its scale")
    still.add_argument("--alone", action="store_true",
                       help="with --stress, draw its elements without the rest of the model")
    still.add_argument("--data", help="in place of --dofs, one frame of data played on the "
                                      "geometry: measured motion, or modal coordinates")
    still.add_argument("--shapes", help="in place of --dofs, one frame of a shape set's mode, or "
                                        "the set --data's modal coordinates are of")
    still.add_argument("--mode", type=int, default=1,
                       help="the mode drawn, from 1, when there is no --data (default 1)")
    still.add_argument("--at", type=float,
                       help="the instant drawn: a time in --data (default its first sample), or "
                            "the fraction of a mode's cycle (default 0.25, its full deflection)")
    still.add_argument("--scale", type=float, default=1.0,
                       help="times the app's own amplitude (default 1)")
    _coloring_arguments(still)
    screens = commands.add_parser(
        "screens", help="picture the app's own window at each step of a script, with no "
        "window open (needs Chrome, Chromium or Edge)")
    screens.add_argument("steps", help="the steps, a JSON list (hertzforge.screens.run_steps)")
    screens.add_argument("-o", "--output", required=True, help="the folder the pictures go in")
    screens.add_argument("--size", default="1440x900",
                         help="the window, WIDTHxHEIGHT in CSS pixels (default 1440x900)")
    screens.add_argument("--scale", type=float, default=2.0,
                         help="pixels drawn to each CSS pixel, from 0.5 to 4 (default 2)")
    screens.add_argument("--theme", default="light", choices=("light", "dark"))
    figure = commands.add_parser(
        "figure",
        help="draw a plot of data, as the app's report draws it, to a PNG with no window open")
    figure.add_argument("project", help="the project file (.hforge)")
    figure.add_argument("-o", "--output", required=True, help="the picture to write (.png)")
    figure.add_argument("--data", required=True, help="the data plotted")
    figure.add_argument("--specification", help="the specification the data is drawn against")
    figure.add_argument("--channel", help="the one channel to draw, by its DOF (as 101Z+)")
    figure.add_argument("--mode", default="curves",
                        choices=("curves", "stage", "cmif", "mac", "map"),
                        help="the plot's reading (default curves)")
    figure.add_argument("--channels", nargs="+", metavar="DOF",
                        help="the records of the data to keep, by response DOF (as 101Z+)")
    figure.add_argument("--component", default="magnitude",
                        choices=("magnitude", "phase", "real", "imag"),
                        help="how a plot of complex data reads (default magnitude)")
    figure.add_argument("--max-points", type=int,
                        help="the most points a curve keeps, every peak and dip kept")
    figure.add_argument("--caption", default="", help="a line written under the plot")
    figure.add_argument("--allow-stale", action="store_true",
                        help="draw data or a specification that rests on what its derivation has "
                             "made again since, with a line under the plot and in the picture's "
                             "data that says so; refused otherwise")
    figure.add_argument("--size", default="1000x600",
                        help="WIDTHxHEIGHT in CSS pixels (default 1000x600)")
    figure.add_argument("--scale", type=float, default=2.0,
                        help="device pixels to a CSS pixel, from 0.5 to 4 (default 2)")
    figure.add_argument("--theme", default="light", choices=("dark", "light"),
                        help="the app's dark or light look (default light)")
    figure.add_argument("--grid", action="store_true",
                        help="lay every control channel out as a table of plots, a row a node "
                             "and a column a direction")
    certificate = commands.add_parser(
        "certificate",
        help="write a station or sensor calibration record as a certificate: a PDF (needs "
             "Chrome, Chromium or Edge) or, for any other suffix, the HTML page")
    certificate.add_argument("record", help="the calibration record (.json) the control "
                                            "service wrote, a station's or a sensor's")
    certificate.add_argument("-o", "--output", required=True,
                             help="the certificate to write (.pdf, or .html)")
    args, rest = parser.parse_known_args(argv)
    if args.command == "certificate":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _certificate(args)
    if args.command == "screens":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _screens(args)
    if args.command == "convert-run":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        from hertzforge.io.run_convert import convert as convert_run
        from hertzforge.io.run_folder import RunFolderError

        try:
            done = convert_run(args.folder, args.output)
        except (RunFolderError, OSError) as error:
            print(f"hertzforge convert-run: {error}")
            return 1
        print(f"wrote {done.path}: {len(done.objects)} objects "
              f"({', '.join(done.objects)})")
        for lack in done.lacked:
            print(f"the run lacked: {lack}")
        return 0
    if args.command == "export-animation":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _export_animation(args)
    if args.command == "record":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _record(args)
    if args.command == "still":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _still(args)
    if args.command == "figure":
        if rest:
            parser.error(f"unrecognized arguments: {' '.join(rest)}")
        return _figure(args)
    if args.command == "serve":
        from hertzforge.service.__main__ import main as serve

        return serve(rest)
    if args.command == "client":
        from hertzforge.client.__main__ import main as client

        return client(rest)
    if args.command == "check-solver":
        from hertzforge.core.sparse_solve import check

        code, said = check()
        print(said)
        return code
    if rest:
        parser.error(f"unrecognized arguments: {' '.join(rest)}")
    return _open_app()


#: the analysis service's usual port; another is picked when it is taken,
#: as when the desktop app is running
APP_PORT = 8791

#: how long `hertzforge` with no command waits after its last browser tab
#: closes before it stops; a reload reconnects within half a second
CLOSED_S = 5.0


def _free(port: int) -> bool:
    """Whether `port` on the loopback address can be listened on."""
    import socket

    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _app_url(host: str, port: int) -> str:
    """The page that opens the interface on the service at `host`:`port`.
    The shell is told the service's address, since it assumes 8791
    otherwise, and that no control service runs beside it, so it leaves out
    the workspaces that need one."""
    return f"http://{host}:{port}/?analysis=ws://{host}:{port}/&control=none"


def _announce(url: str, opener: Callable[[str], bool]) -> None:
    """Say where the interface is and open it with `opener`
    (`webbrowser.open`); where that opens nothing, say to open it by hand."""
    print(f"Hertzforge is open at {url}\nIt stops when its browser tab is closed, "
          "or press Ctrl-C.", flush=True)
    if not opener(url):
        print("No browser could be opened here; open that address in one.", flush=True)


def _open_app() -> int:
    """`hertzforge` with no command: the analysis service started with the
    shell's built pages, and the interface opened in the default browser. In
    a source checkout whose shell is not built, or was built before its
    sources last changed, it is built again first (`build_shell`) where that
    downloads nothing; where it cannot be, one line says why, and an older
    build is served with a line saying it is old. It
    stops `CLOSED_S` seconds after its last browser tab closes; the project
    lives on the tab's connection, so nothing is kept for a tab opened later.
    Where no browser opens (over SSH, on a server) the address is printed to
    open by hand. The control service is not part of the Python package, so
    running a test needs the desktop app."""
    import asyncio
    import logging
    import sys
    import webbrowser

    from hertzforge.service.__main__ import _serve
    from hertzforge.service.server import (
        build_shell,
        shell_folder,
        shell_sources,
        shell_stale,
        shell_unbuildable,
    )

    print(f"Starting Hertzforge {__version__}...", flush=True)
    folder = shell_folder()
    # a source checkout runs its Python as it stands and its shell from the last build, so a
    # build missing or older than the sources is made again first, where nothing is downloaded
    if shell_sources() is not None and (folder is None or shell_stale(folder) is not None):
        why = shell_unbuildable()
        tried = why is None
        if tried:
            print("Building the interface from ui/src (`npm --prefix ui run build`)...",
                  flush=True)
            why = build_shell()
            if why is None:
                folder = shell_folder()
        # a build that failed says why; with no build to fall back on and none tried, the
        # message below names both steps
        if why is not None and (tried or folder is not None):
            print(why, flush=True)
    if folder is None:
        # a fresh clone has neither the shell's packages nor its build, so both steps are named
        print("This install of hertzforge carries no interface. In a source checkout, build it "
              "once with Node.js: `npm ci --prefix ui`, then `npm --prefix ui run build`. "
              "The package from PyPI (`pip install hertzforge`) carries it built, and the "
              "desktop app is at https://hertzforge.com. `hertzforge --help` lists the commands.")
        return 1

    stale = shell_stale(folder)
    if stale is not None:
        print(stale, flush=True)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    port = APP_PORT if _free(APP_PORT) else 0
    try:
        stopped = asyncio.run(_serve("127.0.0.1", port, ready=lambda host, bound: _announce(
            _app_url(host, bound), webbrowser.open), quit_when_closed=CLOSED_S,
            dialogs=True))
    except KeyboardInterrupt:
        return 0
    if stopped:
        return 0
    print("The browser tab was closed; Hertzforge stopped.", flush=True)
    return 0


def _figure(args: argparse.Namespace) -> int:
    """`hertzforge figure`: the project opened and the plot drawn in headless Chrome."""
    from hertzforge.core.made_from import NOT_CURRENT, is_refused, refuse_stale_use
    from hertzforge.figure import FigureError, noted, save_figure
    from hertzforge.project import Project

    try:
        width, height = (int(part) for part in args.size.lower().split("x"))
    except ValueError:
        print(f"hertzforge figure: the size is WIDTHxHEIGHT, as 1000x600, not {args.size!r}")
        return 1
    try:
        project = Project.open(args.project)
    except (OSError, ValueError) as error:
        print(f"hertzforge figure: {error}")
        return 1
    missing = [n for n in (args.data, args.specification) if n is not None and n not in project]
    if missing:
        print(f"hertzforge figure: the project has no object named {missing[0]!r}")
        return 1
    try:
        stale = is_refused(refuse_stale_use, project,
                           [n for n in (args.data, args.specification) if n is not None],
                           allow_stale=args.allow_stale)
    except ValueError as error:
        print(f"hertzforge figure: {str(error).replace('give allow_stale=True', 'add --allow-stale')}")
        return 1
    try:
        out = save_figure(
            args.output, project[args.data],
            specification=project[args.specification] if args.specification else None,
            channel=args.channel, mode=args.mode, name=args.data,
            caption=". ".join(filter(None, (NOT_CURRENT if stale else "", args.caption))),
            theme=args.theme, channels=args.channels, max_points=args.max_points,
            component=args.component, width=width, height=height, scale=args.scale,
            grid=args.grid)
        if stale:
            noted(out, NOT_CURRENT)
    except FigureError as error:
        print(f"hertzforge figure: {error}")
        return 1
    print(f"wrote {out}")
    return 0


def _certificate(args: argparse.Namespace) -> int:
    """`hertzforge certificate`: a calibration record drawn as a certificate."""
    from hertzforge.core.sensor_record import SensorRecordError
    from hertzforge.core.station_record import StationRecordError, write_certificate
    from hertzforge.record import RecordError

    try:
        out = write_certificate(args.record, args.output)
    except (StationRecordError, SensorRecordError, RecordError, OSError) as error:
        print(f"hertzforge certificate: {error}")
        return 1
    print(f"wrote {out}")
    return 0


def _xyz(text: str | None) -> tuple[float, ...] | None:
    """`X,Y,Z` as numbers; ValueError, in words, when it is not."""
    if text is None:
        return None
    try:
        return tuple(float(part) for part in text.split(","))
    except ValueError:
        raise ValueError(f"a direction is three numbers, as 1,0,0, not {text!r}") from None


def _export_animation(args: argparse.Namespace) -> int:
    """`hertzforge export-animation`: the project opened and the animation's page written."""
    from hertzforge.animation import AnimationError, export_animation
    from hertzforge.project import Project

    try:
        project = Project.open(args.project)
        out = export_animation(project, args.output, args.geometry, args.data, args.shapes,
                               mode=args.mode, scale=args.scale, opacity=args.opacity,
                               view=args.view, eye=_xyz(args.eye), up=_xyz(args.up),
                               frame=args.frame, theme=args.theme, title=args.title)
    except (AnimationError, OSError, ValueError) as error:
        print(f"hertzforge export-animation: {error}")
        return 1
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return 0


def _coloring_arguments(command: argparse.ArgumentParser) -> None:
    """The options that color an element shape set's elements as the model moves."""
    command.add_argument("--strain-stress", metavar="SET",
                         help="an element shape set of the geometry whose elements are colored "
                              "as the model moves, the rest gray: --data's modal coordinates "
                              "summed each instant, or its own modes")
    command.add_argument("--quantity", default="stress", choices=("stress", "strain"),
                         help="what --strain-stress colors by (default stress)")
    command.add_argument("--color", default="von_mises",
                         choices=("von_mises", "tresca", "max_principal", "mid_principal",
                                  "min_principal", "xx", "yy", "zz", "xy", "yz", "xz",
                                  "largest"),
                         help="the scalar of the summed tensor (default von_mises)")
    command.add_argument("--color-max", type=float,
                         help="the top of the color scale, a stress in --units' pressure "
                              "or a strain (default: the largest value shown)")
    command.add_argument("--color-groups", nargs="+", metavar="GROUP",
                         help="the element groups colored (default: every element read)")
    command.add_argument("--units", default="m-kg-N-s",
                         help="the display system the stress is said in, such as mm-kg-N-s "
                              "(MPa) or in-slinch-lbf-s (psi) (default m-kg-N-s)")


def _coloring(args: argparse.Namespace) -> dict:
    return {"strain_stress": args.strain_stress, "quantity": args.quantity,
            "color": args.color, "color_max": args.color_max,
            "color_groups": args.color_groups, "units": args.units}


def _record(args: argparse.Namespace) -> int:
    """`hertzforge record`: the project opened, the animation drawn frame by frame in headless
    Chrome and written by ffmpeg."""
    import sys

    from hertzforge.project import Project
    from hertzforge.record import RecordError, Recording, record

    try:
        width, height = (int(part) for part in args.size.lower().split("x"))
    except ValueError:
        print(f"hertzforge record: the size is WIDTHxHEIGHT, as 1920x1080, not {args.size!r}")
        return 1
    try:
        eye, up = _xyz(args.eye), _xyz(args.up)
    except ValueError as error:
        print(f"hertzforge record: {error}")
        return 1
    recording = Recording(
        geometry=args.geometry, data=args.data, shapes=args.shapes, mode=args.mode,
        width=width, height=height, fps=args.fps, speed=args.speed, seconds=args.seconds,
        cycles=args.cycles, scale=args.scale, magnification=args.magnification,
        opacity=args.opacity, view=args.view,
        eye=eye, up=up, frame=args.frame, theme=args.theme, **_coloring(args))
    try:
        project = Project.open(args.project)
    except (OSError, ValueError) as error:
        print(f"hertzforge record: {error}")
        return 1

    def said(done: int, every: int) -> None:
        if done == every or done % 30 == 0:
            print(f"\rframe {done} of {every}", end="", file=sys.stderr, flush=True)

    try:
        out = record(project, recording, args.output, progress=said)
    except (RecordError, ValueError) as error:
        print(f"\nhertzforge record: {error}")
        return 1
    print(f"\nwrote {out}")
    return 0


def _screens(args: argparse.Namespace) -> int:
    """`hertzforge screens`: the steps file run against the app in headless Chrome."""
    from pathlib import Path

    from hertzforge.screens import ScreensError, run_steps

    try:
        width, height = (int(part) for part in args.size.lower().split("x"))
    except ValueError:
        print(f"hertzforge screens: the size is WIDTHxHEIGHT, as 1440x900, not {args.size!r}")
        return 1
    steps_file = Path(args.steps)
    try:
        steps = json.loads(steps_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"hertzforge screens: {steps_file} could not be read as JSON: {error}")
        return 1
    if not isinstance(steps, list) or not all(isinstance(s, dict) for s in steps):
        print("hertzforge screens: the steps file holds a JSON list of steps, each an object")
        return 1
    try:
        written = run_steps(steps, args.output, base=steps_file.resolve().parent, width=width,
                            height=height, scale=args.scale, theme=args.theme)
    except ScreensError as error:
        print(f"hertzforge screens: {error}")
        return 1
    for path in written:
        print(f"wrote {path}")
    return 0


def _still(args: argparse.Namespace) -> int:
    """`hertzforge still`: the project opened and the picture drawn in headless Chrome."""
    from hertzforge.project import Project
    from hertzforge.record import RecordError
    from hertzforge.still import Still, write_still

    try:
        width, height = (int(part) for part in args.size.lower().split("x"))
    except ValueError:
        print(f"hertzforge still: the size is WIDTHxHEIGHT, as 1920x1080, not {args.size!r}")
        return 1
    try:
        eye, up = _xyz(args.eye), _xyz(args.up)
    except ValueError as error:
        print(f"hertzforge still: {error}")
        return 1
    if args.data or args.shapes or args.strain_stress:
        return _frame_still(args, width, height, eye, up)
    # these set up a frame of an animation; with arrows or a stress they would do nothing. Their
    # defaults are Recording's, so a value other than it was typed. A stress takes a scale's top
    # and units
    from dataclasses import fields

    from hertzforge.record import Recording

    default = {f.name: f.default for f in fields(Recording)}
    ignored = [flag for flag, given in (
        ("--at", args.at is not None),
        *((f"--{name.replace('_', '-')}", getattr(args, name) != default[name])
          for name in ("mode", "scale", "quantity", "color", "color_groups",
                       *(() if args.stress else ("color_max", "units"))))) if given]
    if ignored:
        print(f"hertzforge still: {', '.join(ignored)} set up a frame of --data, --shapes or "
              f"--strain-stress; leave them out to draw {'--stress' if args.stress else 'DOF arrows'}")
        return 1
    if args.alone and not args.stress:
        print("hertzforge still: --alone draws the elements of --stress; name a stress with it")
        return 1
    still = Still(geometry=args.geometry, dofs=args.dofs, on=args.on, distance=args.distance,
                  width=width, height=height, opacity=args.opacity, view=args.view, eye=eye,
                  up=up, frame=args.frame, theme=args.theme, labels=args.labels,
                  stress=args.stress, color_max=args.color_max, units=args.units,
                  alone=args.alone)
    try:
        out = write_still(Project.open(args.project), still, args.output)
    except (RecordError, OSError, ValueError) as error:
        print(f"hertzforge still: {error}")
        return 1
    print(f"wrote {out}")
    return 0


def _frame_still(args: argparse.Namespace, width: int, height: int, eye: tuple | None,
                 up: tuple | None) -> int:
    """`hertzforge still` with --data, --shapes or --strain-stress: one frame of the animation
    `hertzforge record` would make, drawn the same way."""
    from hertzforge.project import Project
    from hertzforge.record import RecordError, Recording, picture

    if args.dofs or args.on or args.labels is not None or args.distance is not None:
        print("hertzforge still: a frame of an animation draws no DOF arrows; leave out --dofs, "
              "--on, --distance and --labels")
        return 1
    if args.stress or args.alone:
        print("hertzforge still: --stress is a picture of its own; leave out --data, --shapes and "
              "--strain-stress, or --stress and --alone")
        return 1
    recording = Recording(
        geometry=args.geometry, data=args.data, shapes=args.shapes, mode=args.mode,
        width=width, height=height, scale=args.scale, opacity=args.opacity, view=args.view,
        eye=eye, up=up, frame=args.frame, theme=args.theme, **_coloring(args))
    try:
        out = picture(Project.open(args.project), recording, args.output, args.at)
    except (RecordError, OSError, ValueError) as error:
        print(f"hertzforge still: {error}")
        return 1
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
