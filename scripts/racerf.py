#!/usr/bin/python3

"""
Wrapper script for running RacerF.

"""

import os
import sys
import argparse

from pathlib import Path
from subprocess import run, PIPE, STDOUT

from preprocess import preprocess_to_tmpfile

# SV-COMP mode constants
SV_COMP_MODE = False
SELF = os.path.dirname(os.path.realpath(__file__))
OPAM_SYMLINK = "/tmp/_opam"
OPAM_PATH = os.path.abspath(os.path.join(SELF, "_opam/"))


def remove_if_exists(path):
    Path(path).unlink(missing_ok=True)


class Runner:
    def __init__(self, sv_comp_mode=False, debug=False):
        self.sv_comp_mode = sv_comp_mode or SV_COMP_MODE
        self.debug = debug

        if self.sv_comp_mode:
            self.framac_path = os.path.join(SELF, "_opam/bin/frama-c")
            self.models_path = os.path.join(SELF, "models")
            self.libc_path = os.path.join(SELF, "_opam/share/frama-c/share/libc")
            return

        # Normal mode
        self.framac_path = "frama-c"
        try:
            p = run(["frama-c", "-print-share-path"], capture_output=True)
            path = p.stdout.decode()
            self.libc_path = os.path.join(path, "libc")
        except Exception as e:
            print("Cannot find Frama-C library")
            raise e
        try:
            p = run(["frama-c", "-print-share-path"], capture_output=True)
            path = p.stdout.decode()
            self.models_path = os.path.join(path, "cc/models/")
        except Exception as e:
            print("Cannot find RacerF models")
            raise e

    def __str__(self):
        return f"Binary: {self.framac_path}\nLib: {self.libc_path}\nModels: {self.models_path}"

    def log(self, msg):
        color = "\033[96m"
        white = "\033[0m"
        if self.debug:
            print(color + msg + white, file=sys.stderr)

    def version(self):
        cmd = [self.framac_path, "-racer-version"]
        process = run(cmd)
        return

    def run_racer_once(self, source_file, options):
        silent_kernel = [
            "-eva-verbose=0",
            "-eva-mlevel=1",
            "-kernel-verbose=1",
            "-eva-warn-key=*=inactive",
            "-kernel-warn-key=*=inactive",
        ]

        default = [
            "-eva-precision=0",
            "-eva-context-depth=1",
            "-eva-context-width=1",
            "-absolute-valid-range=0-32",
            "-no-warn-signed-overflow",
        ]

        # This is a hack which should be removed after pthread_once instrumentation
        # is done in a dedicated preprocessing pass
        pthread_models_path = os.path.join(self.models_path, "__racerf_pthread.h")
        if source_file.endswith(".i"):
            pthread_models = []
        else:
            pthread_models = [f'-cpp-extra-args="-include{pthread_models_path}"']

        cmd = [
            self.framac_path,
            f'-cpp-extra-args="-include'
            + os.path.join(self.models_path, "__racerf_atomic_typedefs.h")
            + '"',
            *pthread_models,
            # Needs to be added directly, not with '-include'!
            os.path.join(self.libc_path, "stdlib.h"),
            "-racer",
            "-cc-profile",
            "-cc-stats",
            "-racer-witness-path=witness.yml",
            *silent_kernel,
            *options,
            *default,
            source_file,
        ]

        self.log("Running Frama-C with command: " + " ".join(cmd))
        sys.stdout.flush()

        process = run(cmd, stdout=PIPE, stderr=STDOUT, universal_newlines=True)
        return process

    def run_over_approx(self, source_file, options, orig_source_file):
        options = options + [
            "-cc-thread-approx=over",
            "-cc-nondet-assignments",
            f"-cc-orig-sources={orig_source_file}",
        ]
        return self.run_racer_once(source_file, options)

    def run_under_approx(self, source_file, options, orig_source_file):
        options = [
            "-ulevel=2",
            "-cc-inline",
            "-cc-thread-approx=under",
            f"-cc-orig-sources={orig_source_file}",
        ] + options
        return self.run_racer_once(source_file, options)

    def hotfix_eva_error(self, res):
        if res.returncode == 1 and "Eva not started because globals initialization is not computable." in res.stdout:
            return 0
        return res.returncode

    def print_reason_unknown(self, res1, res2, default="other"):
        out = res1 + res2
        if "Active waiting at" in out:
            reason = "Active waiting"
        elif "Atomic function with implementation" in out:
            reason = "Atomic function"
        elif "Unsupported granularity of _Atomic" in out:
            reason = "_Atomic"
        elif "Semaphores" in out:
            reason = "Semaphores"
        elif "Barriers" in out:
            reason = "Barriers"
        elif "Function pthread_once" in out:
            reason = "pthread_one"
        elif "possible deadlock" in out:
            reason = "possible deadlock"
        elif "Trylock status cannot be checked" in out:
            reason = "trylock"
        elif "No lock" in out or "No unlock" in out or "Escaping local lock" in out:
            reason = "locksets"
        elif "The result may be imprecise" in out:
            reason = "other"
        else:
            reason = None

        if reason is not None:
            print(f"Reason unknown: {reason}")

        return


    def run_racer(self, source_file, options, args, orig_source_file):
        if args.over_approx:
            options += ["-cc-nondet-assignments"]
            res = self.run_over_approx(source_file, options, orig_source_file)
            print(res.stdout)
            return self.hotfix_eva_error(res)
        elif args.under_approx:
            res = self.run_under_approx(source_file, options, orig_source_file)
            print(res.stdout)
            return self.hotfix_eva_error(res)
        else:  # Run both
            res1 = self.run_over_approx(source_file, options, orig_source_file)
            if "[racer] Data race " not in str(res1.stdout):
                print(res1.stdout)  # TODO: stderr?
                return self.hotfix_eva_error(res1)

            self.log("Over-approximation was inconclusive\n")
            # Remove possible witness from over-approx
            remove_if_exists("witness.graphml")

            res2 = self.run_under_approx(source_file, options, orig_source_file)

            if "[racer] Data race " in res2.stdout:
                print(res2.stdout)
                self.print_reason_unknown("", res2.stdout)
                return self.hotfix_eva_error(res2)

            # We need to print this to match our short-sighted defininition of Benchexec's tool info
            print(res1.stdout)
            print(res2.stdout)
            print("[SV-wrapper] The result may be imprecise")
            self.print_reason_unknown(res1.stdout, res2.stdout, default="inconclusive")
            return 0

    def setup(self):
        """
        We need to create symlink to _opam in /tmp to deal with absolute paths".
        """
        if not self.sv_comp_mode:
            return

        if not os.path.exists(OPAM_SYMLINK):
            try:
                opam_path = os.path.abspath(OPAM_PATH)
                os.symlink(OPAM_PATH, OPAM_SYMLINK)
            except Exception:
                print("Initialization of _opam symlink failed")
                raise Exception


def preprocess_sources(source_files):
    acc = []
    for fname in source_files:
        acc.append(preprocess_to_tmpfile(fname, Path(fname).read_text()))
    return acc


def get_preprocessed_sources(cmdline):
    """Splits command line into lists of source files and options."""
    source_files = []
    options = []
    for arg in cmdline:
        if arg.endswith(".i") or arg.endswith(".c"):
            source_files.append(arg)
        else:
            options.append(arg)
    return preprocess_sources(source_files), options, source_files


def parse_args():
    args = sys.argv[1:]
    is_script_arg = lambda x: x.startswith("--")

    # We silently assume that valueas are passed as --opt=value
    script_args = list(filter(is_script_arg, args))
    racerf_args = list(filter(lambda x: not is_script_arg(x), args))

    if not any(arg.startswith("-machdep") for arg in racerf_args):
        racerf_args.append("-machdep=gcc_x86_32")

    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--sv-comp", action="store_true")
    parser.add_argument("--under-approx", action="store_true")
    parser.add_argument("--over-approx", action="store_true")
    return parser.parse_args(script_args), racerf_args


def main():
    args, racerf_args = parse_args()
    runner = Runner(sv_comp_mode=args.sv_comp, debug=args.debug)
    runner.log(str(runner))
    runner.setup()
    if args.version:
        runner.version()
    else:
        sources, options, orig_sources = get_preprocessed_sources(racerf_args)
        if len(sources) != 1:
            print(sources)
            print("Currently, only one source file can be analysed by this wrapper")
            exit(1)
        res = runner.run_racer(sources[0], options, args, orig_sources[0])
        exit(res)


if __name__ == "__main__":
    main()
