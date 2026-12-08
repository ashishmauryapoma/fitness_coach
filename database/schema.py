"""Worksheet names and column layouts.

Columns listed in the project spec come first, in spec order. Extra columns
needed for safe corrections, deduplication and multi-user support are appended
at the end so the spec layout stays intact.
"""

EXERCISE_LOGS = "Exercise_Logs"
DAILY_SUMMARY = "Daily_Summary"
WEEKLY_PROGRESS = "Weekly_Progress"
MONTHLY_PROGRESS = "Monthly_Progress"
FITNESS_PROFILE = "Fitness_Profile"
WORKOUT_PLANS = "Workout_Plans"
AI_RECOMMENDATIONS = "AI_Recommendations"
PERSONAL_RECORDS = "Personal_Records"
WELLNESS_LOGS = "Wellness_Logs"
BOT_STATE = "Bot_State"
PROCESSED_UPDATES = "Processed_Updates"

SCHEMA: dict[str, list[str]] = {
    EXERCISE_LOGS: [
        "Log_ID", "User_ID", "Date", "Timestamp", "Exercise_Name", "Category", "Sets",
        "Reps_Per_Set", "Total_Reps", "Weight_KG", "Distance_KM", "Duration_Minutes",
        "Notes", "Source", "Created_At",
        # extensions
        "Status", "Corrects_Log_ID", "Fingerprint", "Message_ID", "Batch_ID",
    ],
    DAILY_SUMMARY: [
        "Date", "Total_Exercises", "Total_Exercise_Duration", "Walking_Distance", "Running_Distance",
        "Total_Pushups", "Total_Pullups", "Total_Squats", "Calories_Estimated",
        "Muscle_Groups_Trained", "Activity_Status",
        "User_ID", "Updated_At",
    ],
    WEEKLY_PROGRESS: [
        "Week_Start", "Week_End", "Total_Workouts", "Total_Distance", "Total_Exercise_Duration",
        "Total_Repetitions", "Exercise_Frequency", "Performance_Changes", "AI_Analysis",
        "User_ID", "Consistency_Percent", "Updated_At",
    ],
    MONTHLY_PROGRESS: [
        "Month", "Month_Start", "Month_End", "Active_Days", "Total_Exercises", "Total_Distance",
        "Total_Exercise_Duration", "Total_Repetitions", "Exercise_Frequency", "Performance_Changes",
        "Personal_Records_Set", "AI_Analysis", "User_ID", "Updated_At",
    ],
    FITNESS_PROFILE: ["User_ID", "Field", "Value", "Updated_At"],
    WORKOUT_PLANS: [
        "Plan_ID", "User_ID", "Created_At", "Week_Start", "Day_Number", "Date", "Day_Type", "Focus",
        "Exercises_JSON", "Warmup", "Cooldown", "Estimated_Duration_Min", "Explanation",
        "Safety_Adjustments", "Model",
    ],
    AI_RECOMMENDATIONS: [
        "Rec_ID", "User_ID", "Created_At", "For_Date", "Rec_Type", "Exercises_JSON", "Reasoning",
        "Safety_Adjustments", "Data_Basis", "Model",
    ],
    PERSONAL_RECORDS: [
        "Record_ID", "User_ID", "Record_Type", "Exercise_Name", "Value", "Unit", "Achieved_Date",
        "Log_ID", "Previous_Value", "Created_At",
    ],
    WELLNESS_LOGS: [
        "Entry_ID", "User_ID", "Date", "Timestamp", "Fatigue_Level", "Sore_Muscle_Groups",
        "Pain_Reported", "Notes", "Created_At",
    ],
    BOT_STATE: ["User_ID", "State_Key", "Value_JSON", "Updated_At"],
    PROCESSED_UPDATES: ["Update_ID", "Received_At"],
}
