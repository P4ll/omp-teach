from auth import verify


def login(body, users):
    email = body['email']
    user = users.get(email)
    if user is None:
        return 401
    return verify(user, body['password'])
