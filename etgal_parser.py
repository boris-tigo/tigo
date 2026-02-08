#!/usr/bin/env python3
"""
Parse Etgal XML files and convert each XML file to a CSV file.
Fetches XML attachments from email, processes them individually, and saves CSV output.
"""

import csv
from datetime import datetime, timedelta
import logging
import os
from pathlib import Path
import xml.etree.ElementTree as ET

from imap_tools import MailBox, AND  # pyright: ignore

# Set up logging
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# Environment Variables
password = os.getenv("mail.mailPassword3")
login = os.getenv("mail.mailUsername3")
server = "imap.gmail.com"
folder = "INBOX"
mail_from = os.getenv("mail_from")
quantity_message_limit = int(os.getenv("quantity_message_limit", 10))
mail_subject = os.getenv("mail_subject")
name_of_attachment = os.getenv("name_of_attachment", ".xml")
output_dir = os.getenv("outputDataDir")


def parse_email(password, login, server, folder, mail_from, name_of_attachment, mail_subject, limit):
    """
    Fetch XML attachments from email that match the given criteria.
    Returns a list of tuples (filename, xml_bytes) without saving files to disk.
    """
    if not password or not login:
        logging.error("Email credentials not found in environment variables")
        logging.error("Required: mail.mailUsername, mail.mailPassword")
        return []

    xml_attachments = []

    try:
        with MailBox(server).login(username=login, password=password, initial_folder=folder) as mailbox:
            # Build query conditions - don't filter by subject in IMAP query (do it after fetching)
            # This avoids Unicode encoding issues with non-ASCII characters (e.g., Hebrew)
            query_conditions = []

            if mail_from:
                query_conditions.append(AND(from_=mail_from))
                logging.info("Filtering emails from: %s", mail_from)

            query_conditions.append(AND(seen=False))
            query = AND(*query_conditions) if query_conditions else AND(seen=False)

            if mail_subject:
                logging.info("Will filter emails with subject (client-side): %s", mail_subject)

            logging.info("Searching for unread emails with XML attachments...")
            # Use charset='utf-8' to handle non-ASCII characters properly
            messages = list(mailbox.fetch(query, limit=limit, mark_seen=False, charset="utf-8"))
            logging.info("Found %s unread message(s)", len(messages))

            seen_uids = []

            for msg in messages:
                # Filter by subject substring after fetching (client-side filtering)
                # This avoids Unicode encoding issues when building IMAP queries
                subject_ok = True
                if mail_subject:
                    subject_ok = mail_subject.lower() in (msg.subject or "").lower()
                    if not subject_ok:
                        logging.debug("Skipping message UID=%s (subject doesn't match)", msg.uid)

                if not subject_ok:
                    continue

                message_has_attachments = False

                for att in msg.attachments:
                    filename = att.filename or ""

                    # Check if attachment matches the name filter
                    if name_of_attachment and name_of_attachment not in filename:
                        logging.debug(
                            "Attachment '%s' doesn't match filter '%s'. Skipping.",
                            filename,
                            name_of_attachment,
                        )
                        continue

                    # Check if it's an XML file
                    if not filename.lower().endswith(".xml"):
                        logging.debug("Attachment '%s' is not an XML file. Skipping.", filename)
                        continue

                    # Store attachment data in memory (don't save to disk)
                    xml_attachments.append((filename, att.payload))
                    logging.info("Found XML attachment: %s", filename)
                    message_has_attachments = True

                # Mark message as seen if we collected attachments from it
                if message_has_attachments:
                    seen_uids.append(msg.uid)

            # Mark processed messages as seen
            if seen_uids:
                mailbox.flag(seen_uids, "\\Seen", True)
                logging.info("Marked %s message(s) as read", len(seen_uids))

            logging.info("Total XML attachments found: %s", len(xml_attachments))
            return xml_attachments

    except Exception as e:
        logging.error("Error accessing mailbox: %s", e, exc_info=True)
        return []


def cleanup_old_files(ok_folder_path: str, days: int = 30) -> None:
    """
    Delete files in the 'ok' folder older than specified days.
    Efficiently handles thousands of files.

    Args:
        ok_folder_path: Path to the 'ok' folder
        days: Number of days threshold (default: 30 for 1 month)
    """
    if not os.path.exists(ok_folder_path):
        logging.warning("OK folder not found: %s. Skipping cleanup.", ok_folder_path)
        return

    cutoff_date = datetime.now() - timedelta(days=days)
    deleted_count = 0
    error_count = 0

    logging.info("Starting cleanup of files older than %s days in: %s", days, ok_folder_path)

    try:
        # Use os.scandir for better performance with large directories
        with os.scandir(ok_folder_path) as entries:
            for entry in entries:
                if entry.is_file():
                    try:
                        file_mtime = datetime.fromtimestamp(entry.stat().st_mtime)
                        if file_mtime < cutoff_date:
                            os.remove(entry.path)
                            deleted_count += 1
                            if deleted_count % 100 == 0:
                                logging.info("Deleted %s files so far...", deleted_count)
                    except Exception as e:
                        error_count += 1
                        logging.warning("Failed to delete %s: %s", entry.path, e)

        if deleted_count > 0:
            logging.info(
                "Cleanup completed: Deleted %s old file(s) from %s",
                deleted_count,
                ok_folder_path,
            )
        else:
            logging.info("No files older than %s days found in %s", days, ok_folder_path)

        if error_count > 0:
            logging.warning("Encountered %s error(s) during cleanup", error_count)

    except Exception as e:
        logging.error("Error during cleanup: %s", e, exc_info=True)


def parse_xml_bytes(xml_bytes: bytes, filename: str = "") -> list[dict]:
    """
    Parse XML data from bytes and extract all Dataset elements.
    Returns a list of dictionaries, one per Dataset.

    Args:
        xml_bytes: XML data as bytes
        filename: Optional filename for error logging
    """
    datasets = []

    try:
        # Parse XML from bytes
        root = ET.fromstring(xml_bytes)

        # Extract all Dataset elements
        for dataset in root.findall("Dataset"):
            dataset_data = {
                "IP": dataset.get("IP", ""),
                "tw1": dataset.findtext("tw1", ""),
                "tw2": dataset.findtext("tw2", ""),
                "tw3": dataset.findtext("tw3", ""),
                "tw4": dataset.findtext("tw4", ""),
                "Value": dataset.findtext("Value", ""),
                "Date": dataset.findtext("Date", ""),
                "Time": dataset.findtext("Time", ""),
            }
            datasets.append(dataset_data)

    except ET.ParseError as e:
        logging.error("Error parsing XML %s: %s", filename, e)
    except Exception as e:
        logging.error("Error processing XML %s: %s", filename, e)

    return datasets


def round_to_nearest_half_hour(time_str: str) -> tuple[str, str]:
    """
    Round time to nearest half hour and return both :00 and :30 intervals.

    Args:
        time_str: Time string in format "HH:MM:SS"

    Returns:
        Tuple of (rounded_time_00, rounded_time_30) in format "HH:MM"
    """
    try:
        # Parse time string
        time_obj = datetime.strptime(time_str, "%H:%M:%S")
        hour = time_obj.hour
        minute = time_obj.minute

        # Round to nearest half hour
        if minute < 15:
            # Round down to :00
            rounded_hour = hour
        elif minute < 45:
            # Round to :30
            rounded_hour = hour
        else:
            # Round up to next hour :00
            rounded_hour = (hour + 1) % 24

        # Create two 30-minute intervals for the rounded hour
        time_00 = f"{rounded_hour:02d}:00"
        time_30 = f"{rounded_hour:02d}:30"

        return (time_00, time_30)
    except Exception as e:
        logging.error("Error parsing time %s: %s", time_str, e)
        return (time_str[:5], time_str[:5])


def process_datasets_for_30min_resolution(datasets: list[dict]) -> list[dict]:
    """
    Process datasets to split into 30-minute resolution.
    Each record is split into two 30-minute intervals, values are divided by 2 and 27.8.

    Args:
        datasets: List of dataset dictionaries

    Returns:
        List of processed datasets with 30-minute resolution
    """
    processed = []

    for dataset in datasets:
        try:
            value_str = dataset.get("Value", "0")
            value = float(value_str) if value_str else 0.0

            # Divide by 2 for 30-minute split, then by 27.8
            half_value = (value / 2.0) / 27.8

            time_str = dataset.get("Time", "00:00:00")
            time_00, time_30 = round_to_nearest_half_hour(time_str)

            # Create two records: one for :00 and one for :30
            record_00 = dataset.copy()
            record_00["Time"] = time_00
            record_00["Value"] = f"{half_value:.6f}"

            record_30 = dataset.copy()
            record_30["Time"] = time_30
            record_30["Value"] = f"{half_value:.6f}"

            processed.append(record_00)
            processed.append(record_30)

        except Exception as e:
            logging.error("Error processing dataset: %s", e)
            # Keep original if processing fails
            processed.append(dataset)

    return processed


def parse_xml_to_csv(xml_bytes: bytes, filename: str, output_dir: str) -> None:
    """
    Parse XML data from bytes and convert it to a CSV file with the same name.

    Args:
        xml_bytes: XML data as bytes
        filename: Original XML filename (used to generate CSV filename)
        output_dir: Directory where CSV file will be saved
    """
    # Parse XML from bytes
    logging.info("Processing: %s", filename)
    datasets = parse_xml_bytes(xml_bytes, filename)

    if not datasets:
        logging.warning("No datasets found in %s", filename)
        return

    logging.info("  Extracted %s dataset(s)", len(datasets))

    # Process datasets for 30-minute resolution
    processed_datasets = process_datasets_for_30min_resolution(datasets)
    logging.info("  Created %s 30-minute interval records", len(processed_datasets))

    # Create CSV filename with same name as XML (change extension)
    xml_file = Path(filename)
    csv_filename = xml_file.stem + ".csv"
    output_csv_path = os.path.join(output_dir, csv_filename)

    # Write to CSV
    fieldnames = ["IP", "tw1", "tw2", "tw3", "tw4", "Value", "Date", "Time"]

    with open(output_csv_path, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(processed_datasets)

    logging.info("Successfully created CSV file: %s", output_csv_path)


def main():
    """Main entry point."""
    # Check if output directory is configured
    if not output_dir:
        logging.error("outputDataDir environment variable is required but not set")
        return

    # Ensure output directory exists
    os.makedirs(output_dir, exist_ok=True)

    # Fetch XML attachments from email (returns list of (filename, bytes) tuples)
    logging.info("=== Fetching XML files from email ===")
    xml_attachments = parse_email(
        password=password,
        login=login,
        server=server,
        folder=folder,
        mail_from=mail_from,
        name_of_attachment=name_of_attachment,
        mail_subject=mail_subject,
        limit=quantity_message_limit,
    )

    # Process XML files individually and create CSV for each (without saving XML files)
    logging.info("=== Processing XML files ===")
    for filename, xml_bytes in xml_attachments:
        parse_xml_to_csv(xml_bytes, filename, output_dir)

    # Clean up old files from 'ok' folder after CSV creation
    logging.info("=== Cleaning up old files from 'ok' folder ===")
    ok_folder_path = os.path.join(output_dir, "ok")
    cleanup_old_files(ok_folder_path, days=30)  # 30 days = approximately 1 month

    logging.info("=== Script completed successfully ===")


if __name__ == "__main__":
    main()
