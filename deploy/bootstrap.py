"""Initialize an empty production schema; never import workstation users or records."""
import argparse
from getpass import getpass

from app import app, db, user_datastore
from flask_security import hash_password


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--new-student", metavar="USERNAME")
    args = parser.parse_args()
    with app.app_context():
        db.create_all()
        if not args.new_student:
            return
        if user_datastore.find_user(username=args.new_student):
            parser.error("Account already exists; no changes made")
        password = getpass("New student password (at least 12 characters): ")
        if len(password) < 12 or password != getpass("Confirm password: "):
            parser.error("Passwords differ or are too short")
        role = user_datastore.find_or_create_role(name="student")
        user_datastore.create_user(username=args.new_student, email=args.new_student+"@example.invalid",
                                   password=hash_password(password), roles=[role])
        db.session.commit()


if __name__ == "__main__":
    main()
