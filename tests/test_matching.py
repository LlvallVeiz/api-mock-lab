import unittest

from api_mock_lab.matching import Request, find_match, subset_match
from api_mock_lab.routes import RouteSet


def rs(*routes):
    return RouteSet.from_dict({"routes": list(routes)})


class TestPathMatching(unittest.TestCase):
    def test_param_extraction(self):
        routes = rs({"id": "u", "method": "GET", "path": "/users/{id}/posts/{post_id}"})
        m = find_match(routes, Request.build("GET", "/users/42/posts/7", {}))
        self.assertIsNotNone(m)
        self.assertEqual(m.path_params, {"id": "42", "post_id": "7"})

    def test_segment_count_must_match(self):
        routes = rs({"method": "GET", "path": "/users/{id}"})
        self.assertIsNone(find_match(routes, Request.build("GET", "/users", {})))
        self.assertIsNone(find_match(routes, Request.build("GET", "/users/1/extra", {})))

    def test_method_must_match(self):
        routes = rs({"method": "POST", "path": "/users"})
        self.assertIsNone(find_match(routes, Request.build("GET", "/users", {})))

    def test_root_path(self):
        routes = rs({"id": "root", "method": "GET", "path": "/"})
        m = find_match(routes, Request.build("GET", "/", {}))
        self.assertEqual(m.route.id, "root")

    def test_default_route_id(self):
        routes = rs({"method": "get", "path": "/x"})
        self.assertEqual(routes.routes[0].id, "GET /x")


class TestPrecedence(unittest.TestCase):
    def test_static_beats_param_regardless_of_order(self):
        routes = rs(
            {"id": "by-id", "method": "GET", "path": "/users/{id}"},
            {"id": "me", "method": "GET", "path": "/users/me"},
        )
        m = find_match(routes, Request.build("GET", "/users/me", {}))
        self.assertEqual(m.route.id, "me")

    def test_param_route_still_matches_other_values(self):
        routes = rs(
            {"id": "by-id", "method": "GET", "path": "/users/{id}"},
            {"id": "me", "method": "GET", "path": "/users/me"},
        )
        m = find_match(routes, Request.build("GET", "/users/99", {}))
        self.assertEqual(m.route.id, "by-id")
        self.assertEqual(m.path_params, {"id": "99"})

    def test_first_defined_wins_on_tie(self):
        routes = rs(
            {"id": "first", "method": "GET", "path": "/a/{x}"},
            {"id": "second", "method": "GET", "path": "/a/{y}"},
        )
        m = find_match(routes, Request.build("GET", "/a/1", {}))
        self.assertEqual(m.route.id, "first")


class TestMatchers(unittest.TestCase):
    def test_query_subset(self):
        routes = rs({"id": "q", "method": "GET", "path": "/s", "query": {"format": "json"}})
        self.assertIsNotNone(find_match(routes, Request.build("GET", "/s?format=json&page=2", {})))
        self.assertIsNone(find_match(routes, Request.build("GET", "/s?format=xml", {})))
        self.assertIsNone(find_match(routes, Request.build("GET", "/s", {})))

    def test_header_case_insensitive_subset(self):
        routes = rs({"id": "h", "method": "GET", "path": "/s", "headers": {"X-Tenant": "acme"}})
        self.assertIsNotNone(find_match(routes, Request.build("GET", "/s", {"x-tenant": "acme", "Other": "1"})))
        self.assertIsNone(find_match(routes, Request.build("GET", "/s", {"x-tenant": "globex"})))

    def test_body_subset_nested(self):
        routes = rs({"id": "b", "method": "POST", "path": "/s",
                     "body": {"subset": {"user": {"name": "Ada"}}}})
        ok = Request.build("POST", "/s", {}, b'{"user": {"name": "Ada", "age": 30}, "x": 1}')
        bad = Request.build("POST", "/s", {}, b'{"user": {"name": "Bob"}}')
        self.assertIsNotNone(find_match(routes, ok))
        self.assertIsNone(find_match(routes, bad))

    def test_body_plain_dict_is_subset(self):
        routes = rs({"id": "b", "method": "POST", "path": "/s", "body": {"kind": "a"}})
        self.assertIsNotNone(find_match(routes, Request.build("POST", "/s", {}, b'{"kind":"a","n":1}')))

    def test_body_exact_string(self):
        routes = rs({"id": "b", "method": "POST", "path": "/s", "body": {"exact": "ping"}})
        self.assertIsNotNone(find_match(routes, Request.build("POST", "/s", {}, b"ping")))
        self.assertIsNone(find_match(routes, Request.build("POST", "/s", {}, b"ping!")))

    def test_body_exact_json(self):
        routes = rs({"id": "b", "method": "POST", "path": "/s", "body": {"json": {"a": 1}}})
        self.assertIsNotNone(find_match(routes, Request.build("POST", "/s", {}, b'{"a": 1}')))
        self.assertIsNone(find_match(routes, Request.build("POST", "/s", {}, b'{"a": 1, "b": 2}')))

    def test_subset_match_bool_not_int(self):
        self.assertFalse(subset_match({"a": True}, {"a": 1}))
        self.assertTrue(subset_match({"a": True}, {"a": True}))

    def test_subset_match_list_prefix(self):
        self.assertTrue(subset_match({"a": [1, {"b": 2}]}, {"a": [1, {"b": 2, "c": 3}, 9]}))
        self.assertFalse(subset_match({"a": [1, 2]}, {"a": [1]}))


if __name__ == "__main__":
    unittest.main()
