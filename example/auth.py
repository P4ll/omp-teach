def verify(user, password):
    if not user.check_password(password):
        return 401
    return 200
