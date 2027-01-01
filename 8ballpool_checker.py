import os
import random
import time
from datetime import datetime, timedelta

def get_fake_name():
    first_names = ["John", "Mike", "Anna", "Zane", "Lily", "Chris", "Leo"]
    last_names = ["Smith", "Doe", "Anderson", "Lee", "Park", "Brown", "Davis"]
    return random.choice(first_names), random.choice(last_names)

def simulate_8ball_checker():
    print("🎱 8 Ball Pool Account Checker Simulator 🎱")

    file_name = input("📂 Enter 8 Ball Pool account file (e.g., 8ball.txt): ")

    if not os.path.exists(file_name):
        print("\033[91m[✘] File not found! Please check the filename.\033[0m")
        return

    output_folder = "output_8ball"
    os.makedirs(output_folder, exist_ok=True)

    with open(file_name, "r") as file:
        accounts = file.readlines()

    working_accounts = []
    not_working_accounts = []

    outcomes = [
        ("✅ Login Successful", True, False),
        ("❌ Wrong Password", False, False),
        ("🚫 Account Banned", False, True),
        ("🔐 Verification Required", False, False),
    ]

    for index, line in enumerate(accounts, 1):
        try:
            parts = line.strip().split(":")
            if len(parts) != 2:
                raise ValueError("Line format invalid")
            email, password = parts

            print(f"\n[{index}/{len(accounts)}] Checking {email}...")
            time.sleep(0.5)

            result, success, banned = random.choice(outcomes)
            print(result)

            if success:
                fname, lname = get_fake_name()
                level = random.randint(10, 150)
                coins = random.randint(5000, 10000000)
                cash = random.randint(5, 1000)
                cues_owned = random.randint(3, 50)
                rank = random.choice(["Beginner", "Amateur", "Pro", "Expert", "Legend", "Grandmaster"])
                join_date = datetime.now() - timedelta(days=random.randint(100, 3000))

                info = (
                    f"{email}:{password} | Name: {fname} {lname} | Level: {level} | Coins: {coins} | "
                    f"Cash: {cash} | Cues: {cues_owned} | Rank: {rank} | Joined: {join_date.strftime('%b %d, %Y')} | "
                    f"Checked by: @Kenshirupogi"
                )
                print(f"\033[92m[✔] {info}\033[0m")
                working_accounts.append(info + "\n")

            else:
                fail_info = f"{email}:{password} - {result} | Banned: {banned} | Checked by: @Kenshirupogi"
                print(f"\033[93m[!] {fail_info}\033[0m")
                not_working_accounts.append(fail_info + "\n")

        except Exception as e:
            print(f"\033[91m[✘] Invalid format at line #{index} — {str(e)}\033[0m")

    # Save results
    with open(os.path.join(output_folder, "8Ball_Working.txt"), "w") as wf:
        wf.writelines(working_accounts)
    with open(os.path.join(output_folder, "8Ball_Not_Working.txt"), "w") as nwf:
        nwf.writelines(not_working_accounts)

    # Summary
    print(f"\n📊 Total Checked: {len(accounts)}")
    print(f"✅ Working: {len(working_accounts)}")
    print(f"❌ Not Working: {len(not_working_accounts)}")
    print(f"\n\033[92m✅ Done! Results saved in '{output_folder}'\033[0m")

if __name__ == "__main__":
    simulate_8ball_checker()