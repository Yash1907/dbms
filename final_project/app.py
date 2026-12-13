"""Local operational web service using one MySQL login per demo identity."""

from datetime import date, datetime, time, timedelta, timezone
import json
import os
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, request, send_from_directory
from mysql.connector import Error

from .build import DEMO_LOGINS, connect

app = Flask(__name__, static_folder="web", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 8192
app.json.sort_keys = False
app.json.default = lambda value: value.replace(tzinfo=timezone.utc).isoformat() if isinstance(value, datetime) else value.isoformat()
ZONE = ZoneInfo("America/New_York")
METRICS = {
    "checkouts": ("Checkouts", "final_loan_scope", "CheckoutAt", "LoanID", "LoanID,Title,CheckoutLibraryID,CheckoutAt,LoanStatus"),
    "returns": ("Returns", "final_loan_scope", "ReturnedAt", "LoanID", "LoanID,Title,ReturnLibraryID,ReturnedAt"),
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
    if not credentials or credentials.username not in DEMO_LOGINS or DEMO_LOGINS[credentials.username] is None:
        return None
    return connect(credentials.username, credentials.password)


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
                field["MaxInteger"] = min(field["MaxInteger"], offer - 1)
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
            return jsonify(level="warning", message="The browser request could not be verified."), 403
        db = identity_connection()
        if db is None:
            return jsonify(level="warning", message="Sign in with a provisioned demo account."), 401
        with db:
            if request.method == "POST":
                if resource != "workflow":
                    return jsonify(level="warning", message="Unknown action endpoint."), 404
                body = request.get_json()
                if not isinstance(body, dict) or not isinstance(body.get("action"), str) or not isinstance(body.get("fields"), dict):
                    raise ValueError("Provide a workflow action and its fields.")
                return jsonify(query(db, "CALL final_donation(%s,%s,%s)",
                                     (body.get("id"), body["action"], json.dumps(body["fields"])))[0])
            if resource == "session":
                return jsonify(query(db, "SELECT * FROM final_session"))
            if resource == "workflow":
                return jsonify(metadata(db, request.args.get("id", type=int)))
            if resource == "audit":
                donation_id = request.args.get("id", type=int)
                if not donation_id or donation_id < 1:
                    raise ValueError("Enter a positive donation ID.")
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
            return jsonify(level="warning", message="Unknown endpoint."), 404
    except (TypeError, ValueError, OverflowError) as error:
        return jsonify(level="warning", message=str(error)), 400
    except Error as error:
        if error.errno == 1045:
            return jsonify(level="warning", message="The database did not accept that login."), 401
        if error.errno in (1142, 1370, 31001):
            return jsonify(level="warning", message="This account is not allowed to perform that action."), 403
        if error.errno in (31003, 1205, 1213):
            return jsonify(level="warning", message="Refresh the record and try again."), 409
        if error.errno == 31002:
            return jsonify(level="warning", message=error.msg), 400
        app.logger.error("Database operation failed (MySQL errno %s)", error.errno)
        return jsonify(level="critical", message="The database operation failed. Stop and check the service log."), 503


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("KOHA_WEB_PORT", 8080)))
