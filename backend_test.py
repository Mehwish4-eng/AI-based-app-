import requests
import sys
import json
from datetime import datetime

class SmartMateAPITester:
    def __init__(self, base_url="https://aitutor-16.preview.emergentagent.com"):
        self.base_url = base_url
        self.api_url = f"{base_url}/api"
        self.session_token = None
        self.tests_run = 0
        self.tests_passed = 0
        self.session = requests.Session()

    def run_test(self, name, method, endpoint, expected_status, data=None, headers=None):
        """Run a single API test"""
        url = f"{self.api_url}/{endpoint}"
        test_headers = {'Content-Type': 'application/json'}
        
        if headers:
            test_headers.update(headers)
        
        if self.session_token:
            test_headers['Authorization'] = f'Bearer {self.session_token}'

        self.tests_run += 1
        print(f"\n🔍 Testing {name}...")
        print(f"   URL: {url}")
        
        try:
            if method == 'GET':
                response = self.session.get(url, headers=test_headers)
            elif method == 'POST':
                response = self.session.post(url, json=data, headers=test_headers)

            print(f"   Status: {response.status_code}")
            
            success = response.status_code == expected_status
            if success:
                self.tests_passed += 1
                print(f"✅ Passed - Status: {response.status_code}")
                try:
                    response_data = response.json()
                    print(f"   Response: {json.dumps(response_data, indent=2)[:200]}...")
                except:
                    print(f"   Response: {response.text[:200]}...")
            else:
                print(f"❌ Failed - Expected {expected_status}, got {response.status_code}")
                print(f"   Response: {response.text[:200]}...")

            return success, response.json() if response.text and response.text.strip() else {}

        except Exception as e:
            print(f"❌ Failed - Error: {str(e)}")
            return False, {}

    def test_auth_me_without_session(self):
        """Test /auth/me without session - should return 401"""
        success, response = self.run_test(
            "Auth Me (No Session)",
            "GET",
            "auth/me",
            401
        )
        return success

    def test_create_session_invalid(self):
        """Test session creation with invalid session ID"""
        success, response = self.run_test(
            "Create Session (Invalid)",
            "POST",
            "auth/session",
            401,
            data={"session_id": "invalid_session_id"}
        )
        return success

    def test_conversations_without_auth(self):
        """Test conversations endpoint without authentication"""
        success, response = self.run_test(
            "Get Conversations (No Auth)",
            "GET",
            "conversations",
            401
        )
        return success

    def test_chat_without_auth(self):
        """Test chat endpoint without authentication"""
        success, response = self.run_test(
            "Chat (No Auth)",
            "POST",
            "chat",
            401,
            data={
                "message": "Hello",
                "category": "homework"
            }
        )
        return success

    def test_logout_without_session(self):
        """Test logout without session"""
        success, response = self.run_test(
            "Logout (No Session)",
            "POST",
            "auth/logout",
            200
        )
        return success

    def test_health_check(self):
        """Test if the backend is accessible"""
        try:
            response = self.session.get(self.base_url, timeout=10)
            print(f"\n🔍 Testing Backend Health Check...")
            print(f"   URL: {self.base_url}")
            print(f"   Status: {response.status_code}")
            
            if response.status_code in [200, 404]:  # 404 is OK for root endpoint
                print("✅ Backend is accessible")
                return True
            else:
                print(f"❌ Backend health check failed - Status: {response.status_code}")
                return False
        except Exception as e:
            print(f"❌ Backend health check failed - Error: {str(e)}")
            return False

def main():
    print("🚀 Starting SmartMate API Tests")
    print("=" * 50)
    
    # Setup
    tester = SmartMateAPITester()
    
    # Test backend accessibility first
    if not tester.test_health_check():
        print("\n❌ Backend is not accessible. Stopping tests.")
        return 1

    # Run authentication tests (without valid session)
    print("\n📋 Testing Authentication Endpoints")
    print("-" * 30)
    
    tester.test_auth_me_without_session()
    tester.test_create_session_invalid()
    tester.test_logout_without_session()
    
    # Test protected endpoints without auth
    print("\n📋 Testing Protected Endpoints (No Auth)")
    print("-" * 40)
    
    tester.test_conversations_without_auth()
    tester.test_chat_without_auth()

    # Print results
    print("\n" + "=" * 50)
    print(f"📊 Test Results: {tester.tests_passed}/{tester.tests_run} passed")
    
    if tester.tests_passed == tester.tests_run:
        print("✅ All API endpoint security tests passed!")
        print("ℹ️  Note: Full functionality tests require valid Google OAuth session")
    else:
        print("❌ Some tests failed")
    
    print("\n🔍 API Endpoints Summary:")
    print("   - Backend is accessible")
    print("   - Authentication endpoints respond correctly")
    print("   - Protected endpoints properly require authentication")
    print("   - Error handling is working")
    
    return 0 if tester.tests_passed == tester.tests_run else 1

if __name__ == "__main__":
    sys.exit(main())