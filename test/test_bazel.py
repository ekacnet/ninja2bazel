import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bazel import (
    BazelBuild,
    BazelCCImport,
    BazelCCProtoLibrary,
    BazelGRPCCCProtoLibrary,
    BazelGenRuleTarget,
    BazelProtoLibrary,
    PyBinaryBazelTarget,
    ShBinaryBazelTarget,
    BazelTarget,
    ExportedFile,
    _getPrefix,
    compare_deps,
    compare_imports,
    findCommonPaths,
    globifyPath,
)
from cc_import_parse import parseCCImports


class DummyTarget(BazelTarget):
    pass


class TestBazelTarget(unittest.TestCase):
    def test_cc_import_alias_in_deps(self):
        for alias, expected in (
            ("@fmt", "@fmt//:fmt"),
            ("@jemalloc", "@jemalloc//:jemalloc"),
            ("@fmt//:fmt", "@fmt//:fmt"),
            ("@fmt//:fmt_header_only", "@fmt//:fmt_header_only"),
            ("@fmt//format:fmt", "@fmt//format:fmt"),
        ):
            with self.subTest(alias=alias):
                lines = ["cc_import(", 'name = "external",', f'alias = "{alias}",', ")"]
                (dep,) = parseCCImports(lines, ".")
                consumer = BazelTarget("cc_library", "consumer", ".")
                consumer.addDep(dep)
                output = consumer.asBazel({}, "")["consumer"]
                self.assertIn(f'        "{expected}",', output)

    def test_as_bazel_binary(self):
        b = BazelTarget("cc_binary", "app", "src")
        b.addSrc(ExportedFile("main.cpp", "src"))
        res = b.asBazel({})
        expected = {
            "app": [
                "cc_binary(",
                '    name = "app",',
                "    srcs = [",
                '        ":main.cpp",',
                "    ],",
                "    linkopts = [",
                "    ],",
                '    visibility = ["//visibility:public"],',
                ")",
            ]
        }
        self.assertEqual(res, expected)

    def test_cc_targets_emit_explicit_rules_cc_load(self):
        self.assertEqual(
            BazelTarget("cc_library", "lib", "src").getGlobalImport(),
            'load("@rules_cc//cc:defs.bzl", "cc_library")',
        )
        self.assertEqual(
            BazelTarget("cc_binary", "app", "src").getGlobalImport(),
            'load("@rules_cc//cc:defs.bzl", "cc_binary")',
        )
        self.assertEqual(
            BazelCCProtoLibrary("proto_cc", "src").getGlobalImport(),
            'load("@com_google_protobuf//bazel:cc_proto_library.bzl", "cc_proto_library")',
        )

    def test_py_and_sh_targets_emit_explicit_loads(self):
        self.assertEqual(
            PyBinaryBazelTarget("tool", "src").getGlobalImport(),
            'load("@rules_python//python:defs.bzl", "py_binary")',
        )
        self.assertEqual(
            ShBinaryBazelTarget("tool", "src").getGlobalImport(),
            'load("@rules_shell//shell:sh_binary.bzl", "sh_binary")',
        )


class TestBazelUtils(unittest.TestCase):
    def test_get_prefix(self):
        t1 = BazelTarget("cc_library", "foo", "src")
        self.assertEqual(_getPrefix(t1, "src", defaultPrefix="foo"), "")
        t2 = BazelTarget("cc_library", "bar", "lib")
        self.assertEqual(_getPrefix(t2, "src", defaultPrefix="foo"), "//lib")
        t3 = BazelTarget("cc_library", "ext", "@ext//")
        self.assertEqual(_getPrefix(t3, "src", defaultPrefix="foo"), "@ext//")

    def test_compare_deps(self):
        a = BazelTarget("cc_library", "a", "src")
        b = BazelTarget("cc_library", "b", "src")
        cmp = compare_deps(a, b, lambda x: _getPrefix(x, "src", defaultPrefix="foo"))
        self.assertLess(cmp, 0)
        self.assertGreater(
            compare_deps(b, a, lambda x: _getPrefix(x, "src", defaultPrefix="foo")), 0
        )

    def test_compare_imports(self):
        self.assertEqual(compare_imports('load("@a//:foo")', 'load("@a//:foo")'), 0)
        self.assertLess(compare_imports('load("@a//:foo")', 'load("@b//:bar")'), 0)
        self.assertGreater(compare_imports('load("@b//:bar")', 'load("@a//:foo")'), 1 - 1)

    def test_find_common_paths(self):
        paths = [
            "/a/b/c.h",
            "/a/b/d.h",
        ]
        self.assertEqual(findCommonPaths(paths), ["/a/b"])
        paths = ["/a/x/c.h", "/a/y/d.h"]
        res = findCommonPaths(paths)
        self.assertEqual(set(res), {"/a/x", "/a/y"})

    def test_globify_path(self):
        self.assertEqual(globifyPath("src", "h"), "src/**/*.h")

    def test_cc_import_as_bazel(self):
        imp = BazelCCImport("foo")
        imp.setHdrs(["/foo.h"])
        imp.setLocation("src")
        res = imp.asBazel({})
        self.assertIn("foo", res)
        self.assertIn("raw_foo", res)
        self.assertTrue(any("cc_import(" in line for line in res["raw_foo"]))
        self.assertEqual(
            imp.getGlobalImport(),
            'load("@rules_cc//cc:defs.bzl", "cc_import", "cc_library")',
        )
        imp.setSkipWrapping(True)
        self.assertEqual(
            imp.getGlobalImport(),
            'load("@rules_cc//cc:defs.bzl", "cc_import")',
        )


class TestBazelGen(unittest.TestCase):
    def test_gen_additional_deps_splits_c_sources(self) -> None:
        build = BazelBuild("src/")
        target = BazelTarget("cc_library", "lib", "src")
        c_src = ExportedFile("a.c", "src")
        cpp_src = ExportedFile("b.cpp", "src")
        target.addSrc(c_src)
        target.addSrc(cpp_src)
        target.copts.add('"-std=c11"')
        target.copts.add('"-O2"')
        header = ExportedFile("lib.h", "src")
        target.addHdr(header)
        dep = BazelTarget("cc_library", "dep", "src")
        target.addDep(dep)
        build.bazelTargets.add(target)

        build.genAdditionalDeps()

        sublibs = [
            t
            for t in build.bazelTargets
            if isinstance(t, BazelTarget) and t.name == "_lib_c"
        ]
        self.assertEqual(len(sublibs), 1)
        sublib = sublibs[0]
        self.assertIn(c_src, sublib.srcs)
        self.assertNotIn(cpp_src, sublib.srcs)
        self.assertIn(header, sublib.hdrs)
        self.assertIn(dep, sublib.deps)
        self.assertIn(sublib, target.deps)
        self.assertNotIn(c_src, target.srcs)
        self.assertIn(cpp_src, target.srcs)
        self.assertIn('"-std=c11"', sublib.conlyopts)
        self.assertNotIn('"-std=c11"', target.copts)
        self.assertNotIn('"-std=c11"', target.conlyopts)
        self.assertIn('"-O2"', sublib.copts)

    def test_gen_bazel_build_content_includes_various_targets(self) -> None:
        build = BazelBuild("src/")

        proto = BazelProtoLibrary("foo_proto", "src")
        proto.addSrc(ExportedFile("foo.proto", "src"))
        proto.need_helpers_bzl = lambda: False  # type: ignore[attr-defined]

        cc_proto = BazelCCProtoLibrary("foo_proto_cc", "src")
        cc_proto.addDep(proto)
        cc_proto.need_helpers_bzl = lambda: False  # type: ignore[attr-defined]

        grpc = BazelGRPCCCProtoLibrary("foo_proto_cc_grpc", "src")
        grpc.addDep(cc_proto)
        grpc.addSrc(proto)
        grpc.need_helpers_bzl = lambda: False  # type: ignore[attr-defined]

        gen = BazelGenRuleTarget("gen_hdr", "src")
        gen.cmd = "touch $@"
        gen.addOut("generated.h")
        gen_out = next(iter(gen.outs))
        gen.need_helpers_bzl = lambda: False  # type: ignore[attr-defined]

        lib = BazelTarget("cc_library", "mylib", "src")
        lib.addSrc(ExportedFile("lib.cc", "src"))
        lib.addHdr(gen_out, ("include", True))
        lib.addIncludeDir(("include", True))
        lib.addDep(grpc)

        build.bazelTargets.update({proto, cc_proto, grpc, gen, lib})

        content = build.genBazelBuildContent()
        src_content = content["src"]

        self.assertIn("proto_library(", src_content)
        self.assertIn("cc_grpc_library(", src_content)
        self.assertIn("genrule(", src_content)
        self.assertIn("cc_library(", src_content)
        self.assertIn("foo_proto_cc_grpc", src_content)
        self.assertIn("generated.h", src_content)
        self.assertIn(
            'load("@rules_cc//cc:defs.bzl", "cc_library")',
            src_content,
        )
        self.assertIn(
            'load("@com_google_protobuf//bazel:cc_proto_library.bzl", "cc_proto_library")',
            src_content,
        )
        self.assertNotIn('"cc_binary"', src_content)
        self.assertNotIn('"cc_shared_library"', src_content)
        self.assertIn(
            'load("@rules_proto//proto:defs.bzl", "proto_library")', src_content
        )
        self.assertIn(
            'load("@com_github_grpc_grpc//bazel:cc_grpc_library.bzl", "cc_grpc_library")',
            src_content,
        )
        self.assertNotIn(
            'load("//src:helpers.bzl", "add_bazel_out_prefix")', src_content
        )

    def test_gen_bazel_build_content_merges_needed_rules_cc_symbols(self) -> None:
        build = BazelBuild("src/")
        lib = BazelTarget("cc_library", "lib", "src")
        app = BazelTarget("cc_binary", "app", "src")
        build.bazelTargets.update({lib, app})

        src_content = build.genBazelBuildContent()["src"]

        self.assertIn(
            'load("@rules_cc//cc:defs.bzl", "cc_binary", "cc_library")',
            src_content,
        )
        self.assertNotIn(
            'load("@rules_cc//cc:defs.bzl", "cc_binary")\n'
            'load("@rules_cc//cc:defs.bzl", "cc_library")',
            src_content,
        )
        self.assertNotIn('"cc_shared_library"', src_content)
