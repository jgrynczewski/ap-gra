"""The base image in the Dockerfile must be pinned by digest (issue #142)."""
import os
import re
import unittest

DOCKERFILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Dockerfile")


class TestDockerfile(unittest.TestCase):
    def test_external_from_lines_are_pinned_by_digest(self):
        with open(DOCKERFILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
        stages = set()
        from_lines = []
        for line in lines:
            m = re.match(r"\s*FROM\s+(\S+)(?:\s+AS\s+(\S+))?", line, re.IGNORECASE)
            if m:
                from_lines.append(m.group(1))
                if m.group(2):
                    stages.add(m.group(2).lower())
        external = [image for image in from_lines if image.lower() not in stages]
        self.assertTrue(external, "no external base image in the Dockerfile")
        for image in external:
            self.assertTrue(re.search(r"@sha256:[0-9a-f]{64}$", image),
                            "base image without a digest: %s" % image)


if __name__ == "__main__":
    unittest.main()
