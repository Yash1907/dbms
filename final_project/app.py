"""Local operational web service using one MySQL login per demo identity."""

from datetime import date, datetime, time, timedelta, timezone
import json
import os
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from flask import Flask, g, jsonify, request, send_from_directory
from mysql.connector import Error
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, UnsupportedMediaType

from .build import connect

app = Flask(__name__, static_folder="web", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8192
app.json.sort_keys = False
app.json.default = lambda value: value.replace(tzinfo=timezone.utc).isoformat() if isinstance(value, datetime) else value.isoformat()
ZONE = ZoneInfo("America/New_York")
METRICS = {
    "checkouts": ("Checkouts", "final_checkouts", "CheckoutAt", "LoanID", "LoanID,Title,CheckoutLibraryID,CheckoutAt,LoanStatus"),
    "returns": ("Returns", "final_returns", "ReturnedAt", "LoanID", "LoanID,Title,ReturnLibraryID,ReturnedAt"),
    "donations": ("Donations offered", "final_donation_scope", "SubmittedAt", "DonationID", "DonationID,Title,ReceivingLibraryID,OfferedQuantity,DonationStatus,SubmittedAt"),
    "decisions": ("Donations decided", "final_donation_scope", "DecidedAt", "DonationID", "DonationID,Title,AcceptedQuantity,DonationStatus,DecidedAt"),
    "visits": ("Visits", "final_visit_scope", "VisitedAt", "VisitID", "VisitID,LibraryID,VisitedAt,RecordingMethod"),
}


def query(db, sql, params=()):
    with db.cursor(dictionary=True, buffered=True) as cursor:
        cursor.execute(sql, params)
        rows = []
        while True:
            if cursor.with_rows:
                rows.extend(cursor.fetchall())
            if not cursor.nextset():
                return rows


def identity_connection():
    credentials = request.authorization
    if not credentials or credentials.type != "basic" or not re.fullmatch(r"koha_final_[a-z0-9_]{1,21}", credentials.username or ""):
        return None
    return connect(credentials.username, credentials.password)


def positive_id(value, label="ID", optional=False):
    if optional and value is None:
        return None
    if str(value).isascii() and str(value).isdecimal() and 0 < int(value) <= 9007199254740991:
        return int(value)
    raise ValueError(f"Enter a positive whole number for {label}.")


def failure(code, message, status, level="warning"):
    return jsonify(level=level, code=code, message=message, requestId=g.request_id), status


@app.before_request
def request_id():
    g.request_id = uuid4().hex[:12]


@app.after_request
def response_headers(response):
    response.headers["X-Request-ID"] = g.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def day_window():
    day = date.fromisoformat(request.args.get("day", datetime.now(ZONE).date().isoformat()))
    start, end = [datetime.combine(day + timedelta(days=delta), time.min, ZONE).astimezone(timezone.utc).replace(tzinfo=None)
                  for delta in (0, 1)]
    return day, start, end


def page():
    offset = int(request.args.get("offset", 0))
    limit = int(request.args.get("limit", 12))
    if not 0 <= offset <= 1000000 or not 1 <= limit <= 25:
        raise ValueError("Choose a valid page offset and a limit of 1–25 rows.")
    return offset, limit


def output_page(rows, offset, limit):
    return {"rows": rows[:limit], "offset": offset, "hasNext": len(rows) > limit}


def metadata(db, donation_id):
    state = "NEW"
    offer = None
    library = None
    if donation_id is not None:
        rows = query(db, "SELECT DonationStatus,OfferedQuantity,ReceivingLibraryID FROM final_donation_scope WHERE DonationID=%s", (donation_id,))
        if not rows:
            raise ValueError("No donation is visible with that ID.")
        state, offer, library = rows[0].values()
    actions = query(db, "SELECT ActionCode,ActionLabel,QuantityRule FROM DonationTransition t WHERE FromState=%s "
                        "AND EXISTS (SELECT 1 FROM final_session s WHERE s.RoleCode=t.RoleCode) "
                        "AND (t.RoleCode<>'DIRECTOR' OR EXISTS (SELECT 1 FROM final_managed_library WHERE LibraryID=%s)) "
                        "AND (QuantityRule<>'BETWEEN' OR %s>1) ORDER BY ActionCode", (state, library, offer))
    for action in actions:
        fields = query(db, "SELECT f.FieldCode,f.Label,f.FieldType,f.RequiredField,f.IndicatorCode,i.MatchPattern,i.MinInteger,i.MaxInteger "
                           "FROM TransitionField f LEFT JOIN Indicator i USING (IndicatorCode) WHERE FromState=%s AND ActionCode=%s ORDER BY DisplayOrder",
                       (state, action["ActionCode"]))
        for field in fields:
            if action["QuantityRule"] == "BETWEEN" and field["FieldCode"] == "quantity":
                field["MaxInteger"] = min(field["MaxInteger"] or offer - 1, offer - 1)
            if field["FieldType"] == "select":
                field["options"] = query(db, "SELECT ValueCode,Label FROM IndicatorValue WHERE IndicatorCode=%s ORDER BY DisplayOrder",
                                         (field["IndicatorCode"],))
        action["fields"] = fields
    return {"state": state, "actions": actions}


@app.get("/")
def home():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/<resource>", methods=["GET", "POST"])
def api(resource):
    try:
        if request.method == "POST" and request.headers.get("X-Koha-Request") != "web":
            return failure("forbidden", "The browser request could not be verified.", 403)
        db = identity_connection()
        if db is None:
            return failure("login_required", "Sign in with a provisioned library account.", 401)
        with db:
            session = query(db, "SELECT * FROM final_session")
            if not session:
                return failure("forbidden", "This account has no active library role.", 403)
            roles = {row["RoleCode"] for row in session}
            if request.method == "POST":
                body = request.get_json()
                if not isinstance(body, dict):
                    raise ValueError("Send a JSON object.")
                if resource in ("checkout", "return"):
                    if "PATRON" not in roles:
                        return failure("forbidden", "This operation requires a patron account.", 403)
                    library = positive_id(body.get("library"), "library ID")
                    if resource == "checkout":
                        return jsonify(query(db, "CALL final_checkout(%s,%s)", (positive_id(body.get("copy"), "copy ID"), library))[0])
                    query(db, "CALL final_return(%s,%s)", (positive_id(body.get("loan"), "loan ID"), library))
                    return jsonify(returned=True)
                if resource != "workflow":
                    return failure("not_found", "Unknown action endpoint.", 404)
                if not isinstance(body.get("action"), str) or not re.fullmatch(r"[A-Z][A-Z_0-9]{0,79}", body["action"]) or not isinstance(body.get("fields"), dict):
                    raise ValueError("Provide a workflow action and its fields.")
                return jsonify(query(db, "CALL final_donation(%s,%s,%s)",
                                     (positive_id(body.get("id"), "donation ID", optional=True), body["action"], json.dumps(body["fields"])))[0])
            if resource == "session":
                return jsonify(session)
            if resource == "circulation":
                offset, limit = page()
                copies = query(db, "SELECT * FROM final_loanable_copies ORDER BY BookCopyID LIMIT %s OFFSET %s", (limit + 1, offset))
                loan_offset = int(request.args.get("loanOffset", 0))
                if not 0 <= loan_offset <= 1000000:
                    raise ValueError("Choose a valid active-loan page.")
                loans = query(db, "SELECT * FROM final_active_loans ORDER BY LoanID LIMIT %s OFFSET %s", (limit + 1, loan_offset))
                return jsonify(copies=output_page(copies, offset, limit),
                               loans=output_page(loans, loan_offset, limit),
                               libraries=query(db, "SELECT * FROM final_active_libraries ORDER BY LibraryName"))
            if resource == "rejected-attempts":
                offset, limit = page()
                rows = query(db, "SELECT * FROM final_rejected_attempts ORDER BY AttemptID DESC LIMIT %s OFFSET %s", (limit + 1, offset))
                return jsonify(output_page(rows, offset, limit))
            if resource == "workflow":
                return jsonify(metadata(db, positive_id(request.args.get("id"), "donation ID", optional=True)))
            if resource == "audit":
                donation_id = positive_id(request.args.get("id"), "donation ID")
                offset, limit = page()
                rows = query(db, "SELECT EventAt,Entity,Event,ActorPersonID,ActorSystemID,BeforeData,AfterData,ValidTo "
                                 "FROM final_donation_audit WHERE DonationID=%s ORDER BY EventAt,Entity,EventID LIMIT %s OFFSET %s",
                             (donation_id, limit + 1, offset))
                return jsonify(output_page(rows, offset, limit))
            if resource == "dashboard":
                day, start, end = day_window()
                data = []
                for key, (label, table, timestamp, _, _) in METRICS.items():
                    row = query(db, f"SELECT COUNT(*) AS Total FROM {table} WHERE {timestamp}>=%s AND {timestamp}<%s", (start, end))[0]
                    data.append({"key": key, "label": label, "count": row["Total"]})
                return jsonify(day=day.isoformat(), metrics=data)
            if resource in METRICS:
                _, start, end = day_window()
                offset, limit = page()
                _, table, timestamp, key, columns = METRICS[resource]
                rows = query(db, f"SELECT {columns} FROM {table} WHERE {timestamp}>=%s AND {timestamp}<%s "
                                 f"ORDER BY {timestamp} DESC,{key} DESC LIMIT %s OFFSET %s", (start, end, limit + 1, offset))
                return jsonify(output_page(rows, offset, limit))
            return failure("not_found", "Unknown endpoint.", 404)
    except (BadRequest, UnsupportedMediaType):
        return failure("invalid_json", "Send a valid JSON request.", 400)
    except RequestEntityTooLarge:
        return failure("invalid_input", "The request is too large.", 413)
    except (TypeError, ValueError, OverflowError) as error:
        return failure("invalid_input", str(error), 400)
    except Error as error:
        if error.errno == 1045:
            return failure("login_required", "The database did not accept that login.", 401)
        if error.errno in (1142, 1370, 31001):
            return failure("forbidden", "This account is not allowed to perform that action.", 403)
        if error.errno in (31003, 1205, 1213, 1062):
            message = error.msg if error.errno == 31003 else "Refresh the record and try again."
            return failure("retry", message, 409)
        if error.errno == 31002:
            return failure("invalid_input", error.msg, 400)
        record = request.args.get("id", type=int)
        app.logger.error("request=%s resource=%s record=%s mysql_errno=%s", g.request_id, resource, record, error.errno)
        return failure("service_failure", f"The database operation failed. Reference {g.request_id}.", 503, "critical")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("KOHA_WEB_PORT", 8080)))
