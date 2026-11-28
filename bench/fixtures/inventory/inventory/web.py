class Router:
    def __init__(self):
        self.routes = []

    def get(self, path):
        def deco(fn):
            self.routes.append(("GET", path.strip("/").split("/"), fn))
            return fn
        return deco

    def dispatch(self, method, url):
        parts = url.strip("/").split("/")
        for m, pattern, fn in self.routes:
            if m != method or len(pattern) != len(parts):
                continue
            params = {}
            if all(p == q or (p.startswith("<") and not params.update({p[1:-1]: q})) for p, q in zip(pattern, parts)):
                return fn(**params)
        return {"status": 404}


router = Router()
